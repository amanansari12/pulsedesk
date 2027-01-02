"""Automated end-to-end test suite for PulseDesk.

Exercises single-organization, full multi-tenancy, composite foreign-key, and
concurrency/race-condition workflows over real HTTP requests against a running
FastAPI server backed by live PostgreSQL and Redis.

Displays live stage-by-stage progress, verifies persisted DB and Redis state,
cleans up all created test data automatically, and prints a summary report.

Usage:
    uv run python scripts/e2e_test.py
    uv run python scripts/e2e_test.py --base-url http://localhost:8000
    uv run python scripts/e2e_test.py --keep-data
"""

import argparse
import asyncio
import json
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg  # type: ignore[import-untyped]
import httpx
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import settings
from app.workers import tasks

TEST_PASSWORD = "E2eStrongPassword123!"
WEBHOOK_TEST_URL = "https://example.com/pulsedesk-e2e-webhook"
UNIQUE_SEARCH_TERM = "reconciliationxz9"
TOTAL_STAGES = 11


@dataclass
class CheckResult:
    """Single E2E verification result."""

    stage: str
    name: str
    passed: bool
    duration_ms: float
    detail: str = ""


class E2EContext:
    """Shared state, progress printer, and cleanup tracker for one E2E run."""

    def __init__(self, base_url: str, timeout: float) -> None:
        self.run_id = uuid4().hex[:8]
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.current_stage = ""
        self.stage_names: list[str] = []
        self.results: list[CheckResult] = []
        self.created_org_ids: list[UUID] = []
        self.created_user_emails: list[str] = []
        self.created_user_ids: list[UUID] = []
        self.created_delivery_ids: list[UUID] = []
        self.broker_last_id: str = "0-0"

    def start_stage(self, number: int, title: str, description: str) -> None:
        self.current_stage = f"Stage {number}/{TOTAL_STAGES}: {title}"
        self.stage_names.append(self.current_stage)
        print(f"\n{'=' * 76}")
        print(f"[{self.current_stage}]")
        print(f"  {description}")
        print(f"{'-' * 76}")

    def log_step(self, message: str) -> None:
        print(f"  -> {message}")

    def record(
        self,
        name: str,
        passed: bool,
        start_time: float,
        detail: str = "",
    ) -> None:
        duration_ms = round((time.perf_counter() - start_time) * 1000, 1)
        self.results.append(
            CheckResult(self.current_stage, name, passed, duration_ms, detail)
        )
        badge = "PASS" if passed else "FAIL"
        suffix = f" | {detail}" if detail else ""
        print(f"  [{badge}] {name} ({duration_ms} ms){suffix}")

    def assert_true(self, condition: bool, message: str) -> None:
        if not condition:
            raise AssertionError(message)

    def assert_status(
        self,
        response: httpx.Response,
        expected: int,
        context: str,
    ) -> None:
        if response.status_code != expected:
            raise AssertionError(
                f"{context}: expected HTTP {expected}, got {response.status_code} "
                f"body={response.text[:300]}"
            )


class RateLimitAwareClient(httpx.AsyncClient):
    """Async HTTP client that retries on HTTP 429 (Retry-After) and stale sockets."""

    async def request(self, method: str, url: Any, **kwargs: Any) -> httpx.Response:
        for attempt in range(3):
            try:
                response = await super().request(method, url, **kwargs)
            except (httpx.ReadError, httpx.RemoteProtocolError):
                if attempt == 2:
                    raise
                await asyncio.sleep(0.1)
                continue
            if response.status_code != 429 or attempt == 2:
                return response
            retry_after = float(response.headers.get("Retry-After", "1"))
            await asyncio.sleep(max(0.2, retry_after) + 0.1)
        raise AssertionError("Unreachable retry state")


def _auth_header(token: str, request_id: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if request_id is not None:
        headers["X-Request-ID"] = request_id
    return headers


def _to_asyncpg_dsn(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def _run_check(
    ctx: E2EContext,
    name: str,
    coro: Any,
) -> Any:
    """Execute one logical check, recording live PASS/FAIL output."""
    start = time.perf_counter()
    try:
        outcome = await coro
        detail = outcome if isinstance(outcome, str) else ""
        ctx.record(name, True, start, detail=detail)
        return outcome
    except httpx.ConnectError:
        raise
    except Exception as exc:  # noqa: BLE001
        ctx.record(name, False, start, detail=f"{type(exc).__name__}: {exc}")
        return None


async def _expect_fk_violation(
    conn: asyncpg.Connection,
    label: str,
    sql: str,
    *args: Any,
) -> None:
    """Execute a statement inside a rolled-back transaction and require FK failure."""
    violated = False
    try:
        async with conn.transaction():
            await conn.execute(sql, *args)
    except asyncpg.ForeignKeyViolationError:
        violated = True
    if not violated:
        raise AssertionError(f"Expected ForeignKeyViolationError for {label}")


async def _cleanup(
    ctx: E2EContext,
    conn: asyncpg.Connection,
    cache_redis: Redis,
    broker_redis: Redis,
) -> None:
    """Remove all database rows, cache/rate-limit keys, and broker entries."""
    print(f"\n{'-' * 76}")
    print("Cleaning up E2E test data from PostgreSQL and Redis...")

    unique_org_ids = list(dict.fromkeys(ctx.created_org_ids))
    unique_emails = list(dict.fromkeys(ctx.created_user_emails))
    unique_user_ids = list(dict.fromkeys(ctx.created_user_ids))

    async with conn.transaction():
        for org_id in unique_org_ids:
            await conn.execute(
                """
                DELETE FROM webhook_delivery_attempts
                WHERE delivery_id IN (
                    SELECT id FROM webhook_deliveries WHERE organization_id = $1
                )
                """,
                org_id,
            )
            await conn.execute(
                "DELETE FROM webhook_deliveries WHERE organization_id = $1",
                org_id,
            )
            await conn.execute(
                "DELETE FROM webhook_endpoints WHERE organization_id = $1",
                org_id,
            )
            await conn.execute(
                "DELETE FROM sla_breaches WHERE organization_id = $1",
                org_id,
            )
            await conn.execute(
                "DELETE FROM ticket_events WHERE organization_id = $1",
                org_id,
            )
            await conn.execute(
                "DELETE FROM ticket_tags WHERE organization_id = $1",
                org_id,
            )
            await conn.execute(
                "DELETE FROM ticket_comments WHERE organization_id = $1",
                org_id,
            )
            await conn.execute(
                "DELETE FROM tickets WHERE organization_id = $1",
                org_id,
            )
            await conn.execute(
                "DELETE FROM tags WHERE organization_id = $1",
                org_id,
            )
            await conn.execute(
                "DELETE FROM sla_policies WHERE organization_id = $1",
                org_id,
            )
            await conn.execute(
                "DELETE FROM organization_members WHERE organization_id = $1",
                org_id,
            )
            await conn.execute(
                "DELETE FROM organizations WHERE id = $1",
                org_id,
            )

        if unique_emails:
            await conn.execute(
                """
                DELETE FROM refresh_tokens
                WHERE user_id IN (
                    SELECT id FROM users WHERE email = ANY($1::text[])
                )
                """,
                unique_emails,
            )
            await conn.execute(
                "DELETE FROM users WHERE email = ANY($1::text[])",
                unique_emails,
            )

    keys_to_delete: list[str] = []
    for org_id in unique_org_ids:
        async for key in cache_redis.scan_iter(match=f"pulsedesk:cache:org:{org_id}:*"):
            keys_to_delete.append(key)
    for user_id in unique_user_ids:
        keys_to_delete.append(f"rate_limit:user:{user_id}")
    for email in unique_emails:
        async for key in cache_redis.scan_iter(match=f"rate_limit:login:*:{email}"):
            keys_to_delete.append(key)
    if keys_to_delete:
        await cache_redis.delete(*keys_to_delete)

    deleted_broker_entries = 0
    if ctx.created_delivery_ids:
        delivery_strs = {str(did) for did in ctx.created_delivery_ids}
        entries = await broker_redis.xrange(
            "taskiq",
            min=f"({ctx.broker_last_id}",
            max="+",
        )
        entry_ids = [
            entry_id.decode("utf-8") if isinstance(entry_id, bytes) else entry_id
            for entry_id, fields in (entries or [])
            if entry_id is not None
            and any(did in json.dumps(fields) for did in delivery_strs)
        ]
        if entry_ids:
            deleted_broker_entries = int(await broker_redis.xdel("taskiq", *entry_ids))

    print(
        f"Cleanup complete: {len(unique_org_ids)} org(s), "
        f"{len(unique_emails)} user(s), "
        f"{len(keys_to_delete)} Redis key(s), "
        f"{deleted_broker_entries} broker stream entry(ies)."
    )


async def run_e2e(base_url: str, timeout: float, keep_data: bool) -> int:
    ctx = E2EContext(base_url=base_url, timeout=timeout)
    parsed_db = urlsplit(_to_asyncpg_dsn(settings.database_url))

    print("=" * 76)
    print(f"PulseDesk End-to-End Test Suite  |  run_id={ctx.run_id}")
    print(f"  Target API : {ctx.base_url}")
    print(f"  PostgreSQL : {parsed_db.hostname}:{parsed_db.port}{parsed_db.path}")
    print(f"  Redis cache: {settings.redis_cache_url}")
    print(f"  Redis queue: {settings.redis_broker_url}")
    print(f"  Keep data  : {keep_data}")
    print("=" * 76)

    conn = await asyncpg.connect(_to_asyncpg_dsn(settings.database_url))
    cache_redis = Redis.from_url(settings.redis_cache_url, decode_responses=True)
    broker_redis = Redis.from_url(settings.redis_broker_url, decode_responses=True)

    try:
        await cache_redis.ping()
        await broker_redis.ping()
        latest = await broker_redis.xrevrange("taskiq", count=1)
        raw_last_id = latest[0][0] if latest else "0-0"
        ctx.broker_last_id = (
            raw_last_id.decode("utf-8")
            if isinstance(raw_last_id, bytes)
            else (raw_last_id or "0-0")
        )

        async with RateLimitAwareClient(
            base_url=ctx.base_url,
            timeout=ctx.timeout,
        ) as client:
            # ================================================================
            # STAGE 1: HEALTH & OBSERVABILITY
            # ================================================================
            ctx.start_stage(
                1,
                "Health & Observability",
                "Verify liveness, X-Request-ID echo, and readiness of DB + both Redis DBs.",
            )

            async def check_health_live() -> str:
                req_id = f"e2e-live-{ctx.run_id}"
                r1 = await client.get("/health", headers={"X-Request-ID": req_id})
                ctx.assert_status(r1, 200, "/health")
                ctx.assert_true(r1.headers.get("x-request-id") == req_id, "request ID")
                r2 = await client.get("/health/live")
                ctx.assert_status(r2, 200, "/health/live")
                ctx.assert_true(r2.json().get("status") == "ok", "live status ok")
                return f"x-request-id={req_id}"

            async def check_health_ready() -> str:
                r = await client.get("/health/ready")
                ctx.assert_status(r, 200, "/health/ready")
                deps = r.json().get("dependencies", {})
                ctx.assert_true(deps.get("database") == "ok", "db ready")
                ctx.assert_true(deps.get("redis") == "ok", "cache redis ready")
                ctx.assert_true(deps.get("redis_broker") == "ok", "broker redis ready")
                return f"deps={deps}"

            await _run_check(ctx, "Liveness & X-Request-ID echo", check_health_live())
            await _run_check(
                ctx, "Readiness (PostgreSQL + cache + broker)", check_health_ready()
            )

            # ================================================================
            # STAGE 2: AUTHENTICATION & TOKEN SECURITY
            # ================================================================
            ctx.start_stage(
                2,
                "Authentication & Token Security",
                "Verify validation envelopes, registration, login, rotation, reuse detection, and logout.",
            )

            users: dict[str, dict[str, Any]] = {}

            async def register_user(key: str, full_name: str) -> dict[str, Any]:
                email = f"e2e-{key}-{ctx.run_id}@example.com"
                ctx.created_user_emails.append(email)
                r = await client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": email,
                        "password": TEST_PASSWORD,
                        "full_name": full_name,
                    },
                )
                ctx.assert_status(r, 201, f"register {key}")
                body = r.json()
                user_id = await conn.fetchval(
                    "SELECT id FROM users WHERE email = $1", email
                )
                ctx.assert_true(user_id is not None, f"user {key} persisted in DB")
                ctx.created_user_ids.append(user_id)
                info = {
                    "id": str(user_id),
                    "email": email,
                    "access": body["access_token"],
                    "refresh": body["refresh_token"],
                }
                users[key] = info
                return info

            async def check_auth_invalid_and_validation() -> str:
                bad_creds = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": f"nobody-{ctx.run_id}@example.com",
                        "password": TEST_PASSWORD,
                    },
                )
                ctx.assert_status(bad_creds, 401, "invalid credentials")
                ctx.assert_true("error" in bad_creds.json(), "error envelope")

                bad_payload = await client.post(
                    "/api/v1/auth/login",
                    json={"email": "not-an-email", "password": "123"},
                )
                ctx.assert_status(bad_payload, 422, "invalid payload")
                ctx.assert_true(
                    bad_payload.json()["error"]["code"] == "VALIDATION_ERROR",
                    "validation code",
                )

                unauth = await client.get("/api/v1/organizations")
                ctx.assert_status(unauth, 401, "missing bearer token")

                bad_jwt = await client.get(
                    "/api/v1/organizations",
                    headers=_auth_header("invalid.jwt.token"),
                )
                ctx.assert_status(bad_jwt, 401, "invalid jwt")
                return "401/422 envelopes verified"

            async def check_register_all_users() -> str:
                for key, full_name in (
                    ("admin_a", "Admin A"),
                    ("admin_a2", "Admin A2"),
                    ("agent_a", "Agent A"),
                    ("cust_a1", "Customer A1"),
                    ("cust_a2", "Customer A2"),
                    ("admin_b", "Admin B"),
                ):
                    await register_user(key, full_name)
                return f"registered={len(users)} users"

            async def check_duplicate_register_and_login() -> str:
                dup = await client.post(
                    "/api/v1/auth/register",
                    json={
                        "email": users["admin_a"]["email"],
                        "password": TEST_PASSWORD,
                        "full_name": "Duplicate",
                    },
                )
                ctx.assert_status(dup, 409, "duplicate email")

                wrong_pw = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": users["admin_a"]["email"],
                        "password": "WrongPassword123!",
                    },
                )
                ctx.assert_status(wrong_pw, 401, "wrong password")

                ok_login = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": users["admin_a"]["email"],
                        "password": TEST_PASSWORD,
                    },
                )
                ctx.assert_status(ok_login, 200, "valid login")
                users["admin_a"]["access"] = ok_login.json()["access_token"]
                users["admin_a"]["refresh"] = ok_login.json()["refresh_token"]
                return "dup=409, wrong_pw=401, login=200"

            async def check_refresh_rotation_reuse_and_logout() -> str:
                login_r = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": users["admin_b"]["email"],
                        "password": TEST_PASSWORD,
                    },
                )
                ctx.assert_status(login_r, 200, "login for rotation")
                tok1 = login_r.json()["refresh_token"]

                rot_r = await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": tok1},
                )
                ctx.assert_status(rot_r, 200, "refresh rotate")
                tok2 = rot_r.json()["refresh_token"]
                ctx.assert_true(tok2 != tok1, "rotated token differs")

                replay_r = await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": tok1},
                )
                ctx.assert_status(replay_r, 401, "replay rotated token")
                ctx.assert_true(
                    replay_r.json()["error"]["code"] == "REFRESH_TOKEN_REUSE_DETECTED",
                    "reuse error code",
                )

                revoked_r = await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": tok2},
                )
                ctx.assert_status(revoked_r, 401, "family revoked")

                logout_r = await client.post(
                    "/api/v1/auth/logout",
                    json={"refresh_token": users["admin_b"]["refresh"]},
                )
                ctx.assert_status(logout_r, 204, "logout")

                after_logout = await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": users["admin_b"]["refresh"]},
                )
                ctx.assert_status(after_logout, 401, "refresh after logout")
                return "rotation + family reuse revocation + logout verified"

            await _run_check(
                ctx,
                "Invalid credentials, 422 envelope, missing/bad JWT",
                check_auth_invalid_and_validation(),
            )
            await _run_check(
                ctx,
                "Register 6 test users (Org A + Org B)",
                check_register_all_users(),
            )
            await _run_check(
                ctx,
                "Duplicate registration & login",
                check_duplicate_register_and_login(),
            )
            await _run_check(
                ctx,
                "Refresh rotation, reuse detection & logout",
                check_refresh_rotation_reuse_and_logout(),
            )

            # ================================================================
            # STAGE 3: ORGANIZATIONS, MEMBERS & AUTO-CREATED SLA POLICIES
            # ================================================================
            ctx.start_stage(
                3,
                "Organizations, Members & Auto-Created SLA Policies",
                "Verify org creation, automatic default SLA policies, memberships, and RBAC.",
            )

            org_a_id = ""
            org_b_id = ""

            async def check_create_orgs_and_auto_sla() -> str:
                nonlocal org_a_id, org_b_id
                slug_a = f"e2e-org-a-{ctx.run_id}"
                slug_b = f"e2e-org-b-{ctx.run_id}"

                ra = await client.post(
                    "/api/v1/organizations",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={"name": f"E2E Org A {ctx.run_id}", "slug": slug_a},
                )
                ctx.assert_status(ra, 201, "create org A")
                org_a_id = ra.json()["id"]
                ctx.created_org_ids.append(UUID(org_a_id))

                dup_slug = await client.post(
                    "/api/v1/organizations",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={"name": "Duplicate Slug", "slug": slug_a},
                )
                ctx.assert_status(dup_slug, 409, "duplicate org slug")

                rb = await client.post(
                    "/api/v1/organizations",
                    headers=_auth_header(users["admin_b"]["access"]),
                    json={"name": f"E2E Org B {ctx.run_id}", "slug": slug_b},
                )
                ctx.assert_status(rb, 201, "create org B")
                org_b_id = rb.json()["id"]
                ctx.created_org_ids.append(UUID(org_b_id))

                sla_a = await client.get(
                    f"/api/v1/organizations/{org_a_id}/sla-policies",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(sla_a, 200, "get auto SLA policies org A")
                by_prio = {p["priority"]: p for p in sla_a.json()}
                ctx.assert_true(
                    by_prio["high"]["first_response_minutes"] == 30
                    and by_prio["high"]["resolution_minutes"] == 240,
                    "default HIGH SLA policy",
                )
                ctx.assert_true(
                    by_prio["normal"]["first_response_minutes"] == 120
                    and by_prio["normal"]["resolution_minutes"] == 1440,
                    "default NORMAL SLA policy",
                )

                db_sla_count = await conn.fetchval(
                    "SELECT count(*) FROM sla_policies WHERE organization_id = $1",
                    UUID(org_a_id),
                )
                ctx.assert_true(db_sla_count == 2, "2 SLA rows persisted in DB")

                my_orgs = await client.get(
                    "/api/v1/organizations",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(my_orgs, 200, "list my orgs")
                org_ids = {o["id"] for o in my_orgs.json()}
                ctx.assert_true(org_a_id in org_ids, "org A listed")
                ctx.assert_true(org_b_id not in org_ids, "org B hidden")
                return "org_a & org_b created with auto HIGH(30/240) + NORMAL(120/1440)"

            async def check_memberships_and_roles() -> str:
                for key, role in (
                    ("agent_a", "agent"),
                    ("cust_a1", "customer"),
                    ("cust_a2", "customer"),
                ):
                    r = await client.post(
                        f"/api/v1/organizations/{org_a_id}/members",
                        headers=_auth_header(users["admin_a"]["access"]),
                        json={"email": users[key]["email"], "role": role},
                    )
                    ctx.assert_status(r, 201, f"add {key}")

                dup_m = await client.post(
                    f"/api/v1/organizations/{org_a_id}/members",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={"email": users["agent_a"]["email"], "role": "agent"},
                )
                ctx.assert_status(dup_m, 409, "duplicate member")

                members_r = await client.get(
                    f"/api/v1/organizations/{org_a_id}/members",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(members_r, 200, "list members as admin")
                ctx.assert_true(len(members_r.json()) == 4, "4 members in org A")

                cust_list = await client.get(
                    f"/api/v1/organizations/{org_a_id}/members",
                    headers=_auth_header(users["cust_a1"]["access"]),
                )
                ctx.assert_status(cust_list, 403, "customer cannot list members")

                last_admin = await client.patch(
                    f"/api/v1/organizations/{org_a_id}/members/{users['admin_a']['id']}",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={"role": "agent"},
                )
                ctx.assert_status(last_admin, 409, "cannot demote last admin")
                ctx.assert_true(
                    last_admin.json()["error"]["code"] == "LAST_ADMIN_REQUIRED",
                    "last admin code",
                )

                promote = await client.patch(
                    f"/api/v1/organizations/{org_a_id}/members/{users['cust_a2']['id']}",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={"role": "agent"},
                )
                ctx.assert_status(promote, 200, "promote cust_a2")
                demote = await client.patch(
                    f"/api/v1/organizations/{org_a_id}/members/{users['cust_a2']['id']}",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={"role": "customer"},
                )
                ctx.assert_status(demote, 200, "restore cust_a2 to customer")
                return "members=4, RBAC=403, last-admin=409, role roundtrip=200"

            await _run_check(
                ctx,
                "Create Org A & Org B, duplicate slug, auto SLA policies",
                check_create_orgs_and_auto_sla(),
            )
            await _run_check(
                ctx,
                "Memberships, RBAC, last-admin guard & role updates",
                check_memberships_and_roles(),
            )

            # ================================================================
            # STAGE 4: SLA POLICIES
            # ================================================================
            ctx.start_stage(
                4,
                "SLA Policy RBAC & Updates",
                "Verify agents cannot modify SLA policies while admins can update targets.",
            )

            async def check_sla_update() -> str:
                agent_patch = await client.patch(
                    f"/api/v1/organizations/{org_a_id}/sla-policies/high",
                    headers=_auth_header(users["agent_a"]["access"]),
                    json={"first_response_minutes": 15},
                )
                ctx.assert_status(agent_patch, 403, "agent cannot update SLA")

                cust_get = await client.get(
                    f"/api/v1/organizations/{org_a_id}/sla-policies",
                    headers=_auth_header(users["cust_a1"]["access"]),
                )
                ctx.assert_status(cust_get, 200, "customer can view SLA")

                admin_patch = await client.patch(
                    f"/api/v1/organizations/{org_a_id}/sla-policies/high",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={"first_response_minutes": 20, "resolution_minutes": 180},
                )
                ctx.assert_status(admin_patch, 200, "admin updates HIGH SLA")
                ctx.assert_true(
                    admin_patch.json()["first_response_minutes"] == 20
                    and admin_patch.json()["resolution_minutes"] == 180,
                    "updated SLA values",
                )
                return "HIGH SLA updated to 20m / 180m"

            await _run_check(ctx, "SLA RBAC and update", check_sla_update())

            # ================================================================
            # STAGE 5: TICKETS LIFECYCLE, FILTERING & REDIS CACHE
            # ================================================================
            ctx.start_stage(
                5,
                "Tickets Lifecycle, Filtering & Redis Caching",
                "Verify ticket CRUD, state machine, assignment, events, and Redis version invalidation.",
            )

            ticket_id = ""
            tag_id = ""

            async def check_ticket_create_and_lifecycle() -> str:
                nonlocal ticket_id
                agent_create = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets",
                    headers=_auth_header(users["agent_a"]["access"]),
                    json={
                        "title": "Agent attempt",
                        "description": "Should fail.",
                        "priority": "normal",
                    },
                )
                ctx.assert_status(agent_create, 403, "only customers create tickets")

                create_r = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets",
                    headers=_auth_header(users["cust_a1"]["access"]),
                    json={
                        "title": "Payment deducted but order missing",
                        "description": "Charge succeeded without an order.",
                        "priority": "high",
                    },
                )
                ctx.assert_status(create_r, 201, "create ticket")
                t = create_r.json()
                ticket_id = t["id"]
                ctx.assert_true(
                    t["first_response_due_at"] is not None
                    and t["resolution_due_at"] is not None,
                    "SLA deadlines populated",
                )

                list1 = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets?page=1&limit=10",
                    headers=_auth_header(users["cust_a1"]["access"]),
                )
                ctx.assert_status(list1, 200, "list tickets (cache miss)")
                ctx.assert_true(list1.json()["total"] == 1, "1 ticket listed")

                list2 = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets?page=1&limit=10",
                    headers=_auth_header(users["cust_a1"]["access"]),
                )
                ctx.assert_status(list2, 200, "list tickets (cache hit)")
                cache_keys = [
                    k
                    async for k in cache_redis.scan_iter(
                        match=f"pulsedesk:cache:org:{org_a_id}:*"
                    )
                ]
                ctx.assert_true(len(cache_keys) >= 1, "Redis cache keys written")

                version_before = await cache_redis.get(
                    f"pulsedesk:cache:org:{org_a_id}:version"
                )

                bad_tx = await client.patch(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                    headers=_auth_header(users["agent_a"]["access"]),
                    json={"status": "closed"},
                )
                ctx.assert_status(bad_tx, 409, "invalid transition open->closed")

                for next_status in (
                    "in_progress",
                    "waiting_for_customer",
                    "resolved",
                    "closed",
                ):
                    r = await client.patch(
                        f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                        headers=_auth_header(users["agent_a"]["access"]),
                        json={"status": next_status},
                    )
                    ctx.assert_status(r, 200, f"transition to {next_status}")
                    if next_status == "resolved":
                        ctx.assert_true(
                            r.json()["resolved_at"] is not None, "resolved_at set"
                        )

                agent_reopen = await client.patch(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                    headers=_auth_header(users["agent_a"]["access"]),
                    json={"status": "in_progress"},
                )
                ctx.assert_status(agent_reopen, 409, "agent cannot reopen closed")

                admin_reopen = await client.patch(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={"status": "in_progress"},
                )
                ctx.assert_status(admin_reopen, 200, "admin reopens closed")
                ctx.assert_true(
                    admin_reopen.json()["resolved_at"] is None, "resolved_at cleared"
                )

                version_after = await cache_redis.get(
                    f"pulsedesk:cache:org:{org_a_id}:version"
                )
                ctx.assert_true(
                    int(version_after or 0) > int(version_before or 0),
                    "Redis cache invalidated via INCR",
                )

                upd = await client.patch(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                    headers=_auth_header(users["agent_a"]["access"]),
                    json={"title": "Payment issue updated", "priority": "normal"},
                )
                ctx.assert_status(upd, 200, "update title/priority")

                bad_assign = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/assign",
                    headers=_auth_header(users["agent_a"]["access"]),
                    json={"assigned_to": users["cust_a1"]["id"]},
                )
                ctx.assert_status(bad_assign, 409, "cannot assign to customer")

                good_assign = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/assign",
                    headers=_auth_header(users["agent_a"]["access"]),
                    json={"assigned_to": users["agent_a"]["id"]},
                )
                ctx.assert_status(good_assign, 200, "assign to agent")

                filt = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets"
                    f"?status=in_progress&priority=normal&assigned_to={users['agent_a']['id']}"
                    f"&page=1&limit=1",
                    headers=_auth_header(users["agent_a"]["access"]),
                )
                ctx.assert_status(filt, 200, "filter tickets")
                ctx.assert_true(filt.json()["total"] == 1, "filter matches 1 ticket")

                events_r = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/events",
                    headers=_auth_header(users["cust_a1"]["access"]),
                )
                ctx.assert_status(events_r, 200, "get ticket events")
                event_types = {e["event_type"] for e in events_r.json()}
                for expected_event in (
                    "ticket.created",
                    "ticket.status_changed",
                    "ticket.resolved",
                    "ticket.reopened",
                    "ticket.priority_changed",
                    "ticket.assigned",
                ):
                    ctx.assert_true(
                        expected_event in event_types,
                        f"missing event {expected_event}",
                    )
                return (
                    f"cache v{int(version_before or 0)}->v{int(version_after or 0)}, "
                    f"events={len(event_types)}"
                )

            await _run_check(
                ctx,
                "Ticket CRUD, state machine, assign, filter, events & cache INCR",
                check_ticket_create_and_lifecycle(),
            )

            # ================================================================
            # STAGE 6: COMMENTS & FULL-TEXT SEARCH
            # ================================================================
            ctx.start_stage(
                6,
                "Comments & Full-Text Search",
                "Verify first_response_at SLA timestamp rules and PostgreSQL FTS over comments.",
            )

            async def check_comments_and_fts() -> str:
                c1 = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/comments",
                    headers=_auth_header(users["cust_a1"]["access"]),
                    json={"body": "Customer follow-up message."},
                )
                ctx.assert_status(c1, 201, "customer comment")

                t_after_cust = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                    headers=_auth_header(users["cust_a1"]["access"]),
                )
                ctx.assert_true(
                    t_after_cust.json()["first_response_at"] is None,
                    "customer comment does not set first_response_at",
                )

                c2 = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/comments",
                    headers=_auth_header(users["agent_a"]["access"]),
                    json={"body": f"Escalated to {UNIQUE_SEARCH_TERM} engineering."},
                )
                ctx.assert_status(c2, 201, "agent comment")

                t_after_agent = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                    headers=_auth_header(users["agent_a"]["access"]),
                )
                ctx.assert_true(
                    t_after_agent.json()["first_response_at"] is not None,
                    "agent comment sets first_response_at",
                )

                comments_r = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/comments",
                    headers=_auth_header(users["cust_a1"]["access"]),
                )
                ctx.assert_status(comments_r, 200, "list comments")
                ctx.assert_true(len(comments_r.json()) == 2, "2 comments returned")

                fts_hit = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets?q={UNIQUE_SEARCH_TERM}",
                    headers=_auth_header(users["agent_a"]["access"]),
                )
                ctx.assert_status(fts_hit, 200, "FTS match via comment")
                ctx.assert_true(fts_hit.json()["total"] == 1, "FTS returns 1 ticket")

                fts_miss = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets?q=nonexistenttokenzzz",
                    headers=_auth_header(users["agent_a"]["access"]),
                )
                ctx.assert_status(fts_miss, 200, "FTS miss")
                ctx.assert_true(fts_miss.json()["total"] == 0, "FTS returns 0 tickets")
                return "first_response_at set by agent only; FTS hit=1, miss=0"

            await _run_check(
                ctx,
                "Comments, first_response_at & FTS search",
                check_comments_and_fts(),
            )

            # ================================================================
            # STAGE 7: TAGS
            # ================================================================
            ctx.start_stage(
                7,
                "Tags Management",
                "Verify tag RBAC, attach idempotency, ticket filtering by tag, and detach.",
            )

            async def check_tags() -> str:
                nonlocal tag_id
                cust_tag = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/tags",
                    headers=_auth_header(users["cust_a1"]["access"]),
                    json={"name": "billing"},
                )
                ctx.assert_status(cust_tag, 403, "customer cannot add tag")

                add1 = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/tags",
                    headers=_auth_header(users["agent_a"]["access"]),
                    json={"name": "billing"},
                )
                ctx.assert_status(add1, 200, "attach tag")
                tag_id = add1.json()["id"]

                add2 = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/tags",
                    headers=_auth_header(users["agent_a"]["access"]),
                    json={"name": "billing"},
                )
                ctx.assert_status(add2, 200, "re-attach tag idempotent")
                ctx.assert_true(add2.json()["id"] == tag_id, "same tag id")

                tag_filt = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets?tag=billing",
                    headers=_auth_header(users["agent_a"]["access"]),
                )
                ctx.assert_status(tag_filt, 200, "filter by tag")
                ctx.assert_true(tag_filt.json()["total"] == 1, "tag filter hits")

                detach = await client.delete(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/tags/{tag_id}",
                    headers=_auth_header(users["agent_a"]["access"]),
                )
                ctx.assert_status(detach, 204, "detach tag")

                tag_filt_after = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets?tag=billing",
                    headers=_auth_header(users["agent_a"]["access"]),
                )
                ctx.assert_status(tag_filt_after, 200, "filter after detach")
                ctx.assert_true(tag_filt_after.json()["total"] == 0, "tag detached")
                return "attach=200, idempotent=200, filter=1->0"

            await _run_check(ctx, "Tag RBAC, attach, filter & detach", check_tags())

            # ================================================================
            # STAGE 8: WEBHOOKS (CRUD, OUTBOX & MANUAL RETRY)
            # ================================================================
            ctx.start_stage(
                8,
                "Webhooks, Outbox Delivery & Manual Retry",
                "Verify webhook RBAC, URL checks, secret masking, outbox row persistence, and retry rules.",
            )

            webhook_id = ""
            webhook_a2_id = ""
            webhook_b_id = ""
            delivery_id = ""
            delivery_b_id = ""

            async def check_webhooks() -> str:
                nonlocal webhook_id, webhook_a2_id, webhook_b_id
                nonlocal delivery_id, delivery_b_id

                for key in ("cust_a1", "agent_a"):
                    denied = await client.post(
                        f"/api/v1/organizations/{org_a_id}/webhooks",
                        headers=_auth_header(users[key]["access"]),
                        json={
                            "url": WEBHOOK_TEST_URL,
                            "event_types": ["ticket.created"],
                        },
                    )
                    ctx.assert_status(denied, 403, f"{key} cannot create webhook")

                bad_wh = await client.post(
                    f"/api/v1/organizations/{org_a_id}/webhooks",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={
                        "url": "http://127.0.0.1/hook",
                        "event_types": ["ticket.created"],
                    },
                )
                ctx.assert_true(bad_wh.status_code >= 400, "reject unsafe webhook URL")

                create_wh = await client.post(
                    f"/api/v1/organizations/{org_a_id}/webhooks",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={
                        "url": WEBHOOK_TEST_URL,
                        "event_types": ["ticket.created"],
                    },
                )
                ctx.assert_status(create_wh, 201, "create webhook A1")
                wh_body = create_wh.json()
                webhook_id = wh_body["endpoint"]["id"]
                ctx.assert_true(bool(wh_body["secret"]), "one-time secret returned")

                # Second webhook in Org A (does not subscribe to ticket.created).
                create_wh2 = await client.post(
                    f"/api/v1/organizations/{org_a_id}/webhooks",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={
                        "url": f"{WEBHOOK_TEST_URL}-secondary",
                        "event_types": ["ticket.resolved"],
                    },
                )
                ctx.assert_status(create_wh2, 201, "create webhook A2")
                webhook_a2_id = create_wh2.json()["endpoint"]["id"]

                # Webhook in Org B for cross-endpoint / cross-tenant ID mix-up tests.
                create_wh_b = await client.post(
                    f"/api/v1/organizations/{org_b_id}/webhooks",
                    headers=_auth_header(users["admin_b"]["access"]),
                    json={
                        "url": f"{WEBHOOK_TEST_URL}-orgb",
                        "event_types": ["ticket.created"],
                    },
                )
                ctx.assert_status(create_wh_b, 201, "create webhook B")
                webhook_b_id = create_wh_b.json()["endpoint"]["id"]

                list_wh = await client.get(
                    f"/api/v1/organizations/{org_a_id}/webhooks",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(list_wh, 200, "list webhooks")
                first_wh = list_wh.json()[0]
                ctx.assert_true(
                    "secret" not in first_wh and "secret_encrypted" not in first_wh,
                    "secret never exposed on list",
                )

                patch_wh = await client.patch(
                    f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}",
                    headers=_auth_header(users["admin_a"]["access"]),
                    json={"event_types": ["ticket.created", "ticket.comment_added"]},
                )
                ctx.assert_status(patch_wh, 200, "update webhook")

                t2 = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets",
                    headers=_auth_header(users["cust_a1"]["access"]),
                    json={
                        "title": "Webhook trigger ticket",
                        "description": "Creates pending delivery row.",
                        "priority": "normal",
                    },
                )
                ctx.assert_status(t2, 201, "create webhook trigger ticket")

                deliveries_r = await client.get(
                    f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}/deliveries",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(deliveries_r, 200, "list deliveries")
                deliveries = deliveries_r.json()
                ctx.assert_true(len(deliveries) == 1, "1 delivery persisted")
                delivery_id = deliveries[0]["id"]
                ctx.created_delivery_ids.append(UUID(delivery_id))
                ctx.assert_true(
                    deliveries[0]["status"] == "pending", "delivery status pending"
                )

                # Seed a synthetic delivery in Org B for cross-tenant retry checks.
                event_b_id = uuid4()
                ticket_b_id = uuid4()
                sla_b_id = await conn.fetchval(
                    "SELECT id FROM sla_policies WHERE organization_id = $1 "
                    "AND priority = 'normal'",
                    UUID(org_b_id),
                )
                await conn.execute(
                    """
                    INSERT INTO tickets (
                        id, organization_id, created_by, title, description,
                        status, priority, sla_policy_id
                    ) VALUES ($1, $2, $3, 'Org B Ticket', 'Body', 'open', 'normal', $4)
                    """,
                    ticket_b_id,
                    UUID(org_b_id),
                    UUID(users["admin_b"]["id"]),
                    sla_b_id,
                )
                await conn.execute(
                    """
                    INSERT INTO ticket_events (
                        id, organization_id, ticket_id, actor_id, event_type, metadata
                    ) VALUES ($1, $2, $3, $4, 'ticket.created', '{}'::jsonb)
                    """,
                    event_b_id,
                    UUID(org_b_id),
                    ticket_b_id,
                    UUID(users["admin_b"]["id"]),
                )
                delivery_b_uuid = uuid4()
                delivery_b_id = str(delivery_b_uuid)
                await conn.execute(
                    """
                    INSERT INTO webhook_deliveries (
                        id, organization_id, webhook_endpoint_id, ticket_event_id,
                        payload, status
                    ) VALUES ($1, $2, $3, $4, '{}'::jsonb, 'failed')
                    """,
                    delivery_b_uuid,
                    UUID(org_b_id),
                    UUID(webhook_b_id),
                    event_b_id,
                )
                ctx.created_delivery_ids.append(delivery_b_uuid)

                retry_pending = await client.post(
                    f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}"
                    f"/deliveries/{delivery_id}/retry",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(retry_pending, 409, "cannot retry pending delivery")

                await conn.execute(
                    "UPDATE webhook_deliveries SET status = 'failed', "
                    "last_status_code = 500 WHERE id = $1",
                    UUID(delivery_id),
                )
                retry_failed = await client.post(
                    f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}"
                    f"/deliveries/{delivery_id}/retry",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(retry_failed, 202, "manual retry returns 202")
                ctx.assert_true(
                    retry_failed.json()["status"] == "pending", "reset to pending"
                )
                return "CRUD + secret masking + outbox + retry(409/202) verified"

            await _run_check(
                ctx,
                "Webhook CRUD, secret masking, outbox delivery & retry",
                check_webhooks(),
            )

            # ================================================================
            # STAGE 9: FULL MULTI-TENANCY, CACHE ISOLATION & COMPOSITE FKs
            # ================================================================
            ctx.start_stage(
                9,
                "Multi-Tenancy, Cache Isolation & Composite FKs",
                "Verify every cross-tenant read/write returns 404, ID mix-ups fail, caches never leak, and PostgreSQL blocks cross-tenant FKs.",
            )

            async def check_cross_tenant_reads_and_writes() -> str:
                hb = _auth_header(users["admin_b"]["access"])
                ha = _auth_header(users["admin_a"]["access"])

                # Admin B must get 404 on EVERY Org A read and write endpoint.
                cross_tenant_requests: list[
                    tuple[str, str, str, dict[str, Any] | None]
                ] = [
                    ("GET org A", "GET", f"/api/v1/organizations/{org_a_id}", None),
                    (
                        "GET org A members",
                        "GET",
                        f"/api/v1/organizations/{org_a_id}/members",
                        None,
                    ),
                    (
                        "POST org A member",
                        "POST",
                        f"/api/v1/organizations/{org_a_id}/members",
                        {"email": users["admin_b"]["email"], "role": "admin"},
                    ),
                    (
                        "PATCH org A member",
                        "PATCH",
                        f"/api/v1/organizations/{org_a_id}/members/{users['agent_a']['id']}",
                        {"role": "customer"},
                    ),
                    (
                        "GET org A SLA",
                        "GET",
                        f"/api/v1/organizations/{org_a_id}/sla-policies",
                        None,
                    ),
                    (
                        "PATCH org A SLA",
                        "PATCH",
                        f"/api/v1/organizations/{org_a_id}/sla-policies/high",
                        {"first_response_minutes": 1},
                    ),
                    (
                        "GET org A tickets",
                        "GET",
                        f"/api/v1/organizations/{org_a_id}/tickets",
                        None,
                    ),
                    (
                        "POST org A ticket",
                        "POST",
                        f"/api/v1/organizations/{org_a_id}/tickets",
                        {"title": "Injected", "description": "Bad", "priority": "high"},
                    ),
                    (
                        "GET org A ticket",
                        "GET",
                        f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                        None,
                    ),
                    (
                        "PATCH org A ticket",
                        "PATCH",
                        f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                        {"title": "Hijacked"},
                    ),
                    (
                        "DELETE org A ticket",
                        "DELETE",
                        f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                        None,
                    ),
                    (
                        "POST org A assign",
                        "POST",
                        f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/assign",
                        {"assigned_to": users["admin_b"]["id"]},
                    ),
                    (
                        "GET org A comments",
                        "GET",
                        f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/comments",
                        None,
                    ),
                    (
                        "POST org A comment",
                        "POST",
                        f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/comments",
                        {"body": "Cross-tenant injection"},
                    ),
                    (
                        "POST org A tag",
                        "POST",
                        f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/tags",
                        {"name": "hijack"},
                    ),
                    (
                        "DELETE org A tag",
                        "DELETE",
                        f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/tags/{tag_id}",
                        None,
                    ),
                    (
                        "GET org A events",
                        "GET",
                        f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/events",
                        None,
                    ),
                    (
                        "GET org A webhooks",
                        "GET",
                        f"/api/v1/organizations/{org_a_id}/webhooks",
                        None,
                    ),
                    (
                        "POST org A webhook",
                        "POST",
                        f"/api/v1/organizations/{org_a_id}/webhooks",
                        {"url": WEBHOOK_TEST_URL, "event_types": ["ticket.created"]},
                    ),
                    (
                        "PATCH org A webhook",
                        "PATCH",
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}",
                        {"is_active": False},
                    ),
                    (
                        "DELETE org A webhook",
                        "DELETE",
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}",
                        None,
                    ),
                    (
                        "GET org A deliveries",
                        "GET",
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}/deliveries",
                        None,
                    ),
                    (
                        "POST org A retry",
                        "POST",
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/retry",
                        None,
                    ),
                ]
                for label, method, url, payload in cross_tenant_requests:
                    resp = await client.request(method, url, headers=hb, json=payload)
                    ctx.assert_status(resp, 404, f"cross-tenant {label}")

                # Cross-tenant assignee rejected.
                cross_assign = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/assign",
                    headers=ha,
                    json={"assigned_to": users["admin_b"]["id"]},
                )
                ctx.assert_status(cross_assign, 404, "cross-tenant assignee")

                # Cross-endpoint & cross-tenant ID mix-ups inside Org A's URL.
                mixup_requests: list[tuple[str, str, str, dict[str, Any] | None]] = [
                    (
                        "Org B webhook_id in Org A PATCH",
                        "PATCH",
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_b_id}",
                        {"is_active": False},
                    ),
                    (
                        "Org B webhook_id in Org A DELETE",
                        "DELETE",
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_b_id}",
                        None,
                    ),
                    (
                        "Org B webhook_id in Org A deliveries",
                        "GET",
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_b_id}/deliveries",
                        None,
                    ),
                    (
                        "Org B delivery_id in Org A retry",
                        "POST",
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}/deliveries/{delivery_b_id}/retry",
                        None,
                    ),
                    (
                        "Org A delivery A1 under Org A webhook A2",
                        "POST",
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_a2_id}/deliveries/{delivery_id}/retry",
                        None,
                    ),
                ]
                for label, method, url, payload in mixup_requests:
                    resp = await client.request(method, url, headers=ha, json=payload)
                    ctx.assert_status(resp, 404, f"mix-up {label}")

                return (
                    f"{len(cross_tenant_requests)} cross-tenant + "
                    f"{len(mixup_requests)} ID mix-up checks all returned 404"
                )

            async def check_customer_scope_search_and_cache_isolation() -> str:
                h_c1 = _auth_header(users["cust_a1"]["access"])
                h_c2 = _auth_header(users["cust_a2"]["access"])
                hb = _auth_header(users["admin_b"]["access"])
                ha_agent = _auth_header(users["agent_a"]["access"])

                # Warm cache as Customer A1, then verify Customer A2 never gets A1's cached page.
                c1_list = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets?page=1&limit=20",
                    headers=h_c1,
                )
                ctx.assert_status(c1_list, 200, "cust_a1 warm cache")
                ctx.assert_true(c1_list.json()["total"] == 2, "cust_a1 sees 2 tickets")

                c2_list = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets?page=1&limit=20",
                    headers=h_c2,
                )
                ctx.assert_status(c2_list, 200, "cust_a2 list")
                ctx.assert_true(
                    c2_list.json()["total"] == 0,
                    "cust_a2 did NOT receive cust_a1 cached tickets",
                )

                agent_list = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets?page=1&limit=20",
                    headers=ha_agent,
                )
                ctx.assert_status(agent_list, 200, "agent list")
                ctx.assert_true(agent_list.json()["total"] == 2, "agent sees 2 tickets")

                for label, coro in (
                    (
                        "get ticket",
                        client.get(
                            f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                            headers=h_c2,
                        ),
                    ),
                    (
                        "get comments",
                        client.get(
                            f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/comments",
                            headers=h_c2,
                        ),
                    ),
                    (
                        "post comment",
                        client.post(
                            f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/comments",
                            headers=h_c2,
                            json={"body": "Snooping"},
                        ),
                    ),
                    (
                        "get events",
                        client.get(
                            f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/events",
                            headers=h_c2,
                        ),
                    ),
                ):
                    resp = await coro
                    ctx.assert_status(resp, 404, f"other customer {label}")

                org_b_search = await client.get(
                    f"/api/v1/organizations/{org_b_id}/tickets?q={UNIQUE_SEARCH_TERM}",
                    headers=hb,
                )
                ctx.assert_status(org_b_search, 200, "org B search")
                ctx.assert_true(
                    org_b_search.json()["total"] == 0, "org B search isolated"
                )
                return "cache scope isolated, customer=404, cross-tenant FTS=0"

            async def check_all_composite_fks_in_postgres() -> str:
                org_a_uuid = UUID(org_a_id)
                org_b_uuid = UUID(org_b_id)
                ticket_a_uuid = UUID(ticket_id)
                admin_a_uuid = UUID(users["admin_a"]["id"])
                admin_b_uuid = UUID(users["admin_b"]["id"])

                tag_b_id = uuid4()
                await conn.execute(
                    "INSERT INTO tags (id, organization_id, name) VALUES ($1, $2, $3)",
                    tag_b_id,
                    org_b_uuid,
                    f"orgb-{ctx.run_id}",
                )
                ticket_b_id = await conn.fetchval(
                    "SELECT id FROM tickets WHERE organization_id = $1 LIMIT 1",
                    org_b_uuid,
                )
                event_b_id = await conn.fetchval(
                    "SELECT id FROM ticket_events WHERE organization_id = $1 LIMIT 1",
                    org_b_uuid,
                )

                # Cross-tenant tag delete over HTTP must also return 404.
                del_b_tag = await client.delete(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}/tags/{tag_b_id}",
                    headers=_auth_header(users["agent_a"]["access"]),
                )
                ctx.assert_status(del_b_tag, 404, "detach Org B tag from Org A ticket")

                # 1. ticket_tags (Org A ticket + Org B tag)
                await _expect_fk_violation(
                    conn,
                    "ticket_tags cross-tenant",
                    "INSERT INTO ticket_tags (organization_id, ticket_id, tag_id) "
                    "VALUES ($1, $2, $3)",
                    org_a_uuid,
                    ticket_a_uuid,
                    tag_b_id,
                )
                # 2. ticket_comments (Org A org_id + Org B ticket_id)
                await _expect_fk_violation(
                    conn,
                    "ticket_comments cross-tenant",
                    "INSERT INTO ticket_comments (id, organization_id, ticket_id, author_id, body) "
                    "VALUES ($1, $2, $3, $4, 'cross')",
                    uuid4(),
                    org_a_uuid,
                    ticket_b_id,
                    admin_a_uuid,
                )
                # 3. ticket_events (Org A org_id + Org B ticket_id)
                await _expect_fk_violation(
                    conn,
                    "ticket_events cross-tenant",
                    "INSERT INTO ticket_events (id, organization_id, ticket_id, actor_id, event_type, metadata) "
                    "VALUES ($1, $2, $3, $4, 'ticket.created', '{}'::jsonb)",
                    uuid4(),
                    org_a_uuid,
                    ticket_b_id,
                    admin_a_uuid,
                )
                # 4. sla_breaches (Org A org_id + Org B ticket_id)
                await _expect_fk_violation(
                    conn,
                    "sla_breaches cross-tenant",
                    "INSERT INTO sla_breaches (id, organization_id, ticket_id, breach_type, breached_at) "
                    "VALUES ($1, $2, $3, 'first_response', now())",
                    uuid4(),
                    org_a_uuid,
                    ticket_b_id,
                )
                # 5. tickets.assigned_to (Org A ticket assigned to Admin B)
                await _expect_fk_violation(
                    conn,
                    "tickets.assigned_to non-member",
                    "UPDATE tickets SET assigned_to = $1 WHERE id = $2",
                    admin_b_uuid,
                    ticket_a_uuid,
                )
                # 6. webhook_deliveries (Org A delivery -> Org B endpoint)
                await _expect_fk_violation(
                    conn,
                    "webhook_deliveries cross-tenant endpoint",
                    "INSERT INTO webhook_deliveries (id, organization_id, webhook_endpoint_id, ticket_event_id, payload, status) "
                    "VALUES ($1, $2, $3, $4, '{}'::jsonb, 'pending')",
                    uuid4(),
                    org_a_uuid,
                    UUID(webhook_b_id),
                    await conn.fetchval(
                        "SELECT id FROM ticket_events WHERE organization_id = $1 LIMIT 1",
                        org_a_uuid,
                    ),
                )
                # 7. webhook_deliveries (Org A delivery -> Org B ticket_event)
                await _expect_fk_violation(
                    conn,
                    "webhook_deliveries cross-tenant event",
                    "INSERT INTO webhook_deliveries (id, organization_id, webhook_endpoint_id, ticket_event_id, payload, status) "
                    "VALUES ($1, $2, $3, $4, '{}'::jsonb, 'pending')",
                    uuid4(),
                    org_a_uuid,
                    UUID(webhook_id),
                    event_b_id,
                )
                return "7/7 PostgreSQL composite FK constraints blocked cross-tenant writes"

            await _run_check(
                ctx,
                "Cross-tenant reads/writes (23 endpoints) & 5 ID mix-ups -> 404",
                check_cross_tenant_reads_and_writes(),
            )
            await _run_check(
                ctx,
                "Customer visibility, HTTP cache scope isolation & FTS isolation",
                check_customer_scope_search_and_cache_isolation(),
            )
            await _run_check(
                ctx,
                "PostgreSQL composite FK isolation (7/7 cross-tenant checks)",
                check_all_composite_fks_in_postgres(),
            )

            # ================================================================
            # STAGE 10: RACE CONDITIONS & CONCURRENCY
            # ================================================================
            ctx.start_stage(
                10,
                "Race Conditions & Concurrency",
                "Verify FOR UPDATE locks, unique constraints, SKIP LOCKED claims, and idempotent SLA checks under concurrent requests.",
            )

            async def check_parallel_refresh_rotation() -> str:
                login_r = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": users["cust_a1"]["email"],
                        "password": TEST_PASSWORD,
                    },
                )
                ctx.assert_status(login_r, 200, "login for parallel refresh")
                shared_token = login_r.json()["refresh_token"]

                r1, r2 = await asyncio.gather(
                    client.post(
                        "/api/v1/auth/refresh", json={"refresh_token": shared_token}
                    ),
                    client.post(
                        "/api/v1/auth/refresh", json={"refresh_token": shared_token}
                    ),
                )
                statuses = sorted([r1.status_code, r2.status_code])
                ctx.assert_true(
                    statuses == [200, 401],
                    f"expected [200, 401] on parallel refresh, got {statuses}",
                )
                return f"statuses={statuses} (FOR UPDATE prevented double rotation)"

            async def check_parallel_duplicate_org_slug() -> str:
                race_slug = f"e2e-race-org-{ctx.run_id}"
                r1, r2 = await asyncio.gather(
                    client.post(
                        "/api/v1/organizations",
                        headers=_auth_header(users["admin_a"]["access"]),
                        json={"name": "Race Org 1", "slug": race_slug},
                    ),
                    client.post(
                        "/api/v1/organizations",
                        headers=_auth_header(users["admin_a"]["access"]),
                        json={"name": "Race Org 2", "slug": race_slug},
                    ),
                )
                for resp in (r1, r2):
                    if resp.status_code == 201:
                        ctx.created_org_ids.append(UUID(resp.json()["id"]))
                statuses = sorted([r1.status_code, r2.status_code])
                ctx.assert_true(
                    statuses == [201, 409],
                    f"expected [201, 409] on parallel org slug, got {statuses}",
                )
                return f"statuses={statuses}"

            async def check_parallel_duplicate_member_and_last_admin() -> str:
                # Race 1: adding the same user twice concurrently.
                r1, r2 = await asyncio.gather(
                    client.post(
                        f"/api/v1/organizations/{org_a_id}/members",
                        headers=_auth_header(users["admin_a"]["access"]),
                        json={"email": users["admin_a2"]["email"], "role": "admin"},
                    ),
                    client.post(
                        f"/api/v1/organizations/{org_a_id}/members",
                        headers=_auth_header(users["admin_a"]["access"]),
                        json={"email": users["admin_a2"]["email"], "role": "admin"},
                    ),
                )
                dup_statuses = sorted([r1.status_code, r2.status_code])
                ctx.assert_true(
                    dup_statuses == [201, 409],
                    f"expected [201, 409] on parallel add member, got {dup_statuses}",
                )

                # Race 2: two admins try to demote each other simultaneously.
                d1, d2 = await asyncio.gather(
                    client.patch(
                        f"/api/v1/organizations/{org_a_id}/members/{users['admin_a2']['id']}",
                        headers=_auth_header(users["admin_a"]["access"]),
                        json={"role": "agent"},
                    ),
                    client.patch(
                        f"/api/v1/organizations/{org_a_id}/members/{users['admin_a']['id']}",
                        headers=_auth_header(users["admin_a2"]["access"]),
                        json={"role": "agent"},
                    ),
                )
                demote_statuses = sorted([d1.status_code, d2.status_code])
                admin_count = await conn.fetchval(
                    "SELECT count(*) FROM organization_members "
                    "WHERE organization_id = $1 AND role = 'admin'",
                    UUID(org_a_id),
                )
                ctx.assert_true(
                    admin_count >= 1,
                    f"last-admin invariant violated! admin_count={admin_count}",
                )
                ctx.assert_true(
                    demote_statuses in ([200, 403], [200, 409]),
                    f"expected [200, 403] or [200, 409] on mutual demotion, got {demote_statuses}",
                )

                # Restore admin_a as admin if admin_a2 won the race.
                remaining_admin_id = await conn.fetchval(
                    "SELECT user_id FROM organization_members "
                    "WHERE organization_id = $1 AND role = 'admin' LIMIT 1",
                    UUID(org_a_id),
                )
                if str(remaining_admin_id) != users["admin_a"]["id"]:
                    await client.patch(
                        f"/api/v1/organizations/{org_a_id}/members/{users['admin_a']['id']}",
                        headers=_auth_header(users["admin_a2"]["access"]),
                        json={"role": "admin"},
                    )
                return f"dup_member={dup_statuses}, mutual_demote={demote_statuses}, admins={admin_count}"

            async def check_parallel_tag_and_status_transitions() -> str:
                # Create a dedicated fresh OPEN ticket for concurrency tests.
                rt = await client.post(
                    f"/api/v1/organizations/{org_a_id}/tickets",
                    headers=_auth_header(users["cust_a1"]["access"]),
                    json={
                        "title": "Concurrency race ticket",
                        "description": "Tests parallel tags and status updates.",
                        "priority": "high",
                    },
                )
                ctx.assert_status(rt, 201, "create race ticket")
                race_ticket_id = rt.json()["id"]

                # Race 1: attach the exact same brand-new tag name concurrently.
                race_tag_name = f"racetag-{ctx.run_id}"
                t1, t2 = await asyncio.gather(
                    client.post(
                        f"/api/v1/organizations/{org_a_id}/tickets/{race_ticket_id}/tags",
                        headers=_auth_header(users["agent_a"]["access"]),
                        json={"name": race_tag_name},
                    ),
                    client.post(
                        f"/api/v1/organizations/{org_a_id}/tickets/{race_ticket_id}/tags",
                        headers=_auth_header(users["agent_a"]["access"]),
                        json={"name": race_tag_name},
                    ),
                )
                tag_statuses = sorted([t1.status_code, t2.status_code])
                ctx.assert_true(
                    all(s in (200, 409) for s in tag_statuses) and 200 in tag_statuses,
                    f"unexpected parallel tag statuses: {tag_statuses}",
                )
                db_tag_count = await conn.fetchval(
                    "SELECT count(*) FROM tags WHERE organization_id = $1 AND name = $2",
                    UUID(org_a_id),
                    race_tag_name,
                )
                db_link_count = await conn.fetchval(
                    "SELECT count(*) FROM ticket_tags WHERE ticket_id = $1",
                    UUID(race_ticket_id),
                )
                ctx.assert_true(db_tag_count == 1, "exactly 1 tag created")
                ctx.assert_true(db_link_count == 1, "exactly 1 ticket_tag link")

                # Race 2: concurrent status changes (open -> in_progress vs open -> resolved).
                s1, s2 = await asyncio.gather(
                    client.patch(
                        f"/api/v1/organizations/{org_a_id}/tickets/{race_ticket_id}",
                        headers=_auth_header(users["agent_a"]["access"]),
                        json={"status": "in_progress"},
                    ),
                    client.patch(
                        f"/api/v1/organizations/{org_a_id}/tickets/{race_ticket_id}",
                        headers=_auth_header(users["agent_a"]["access"]),
                        json={"status": "resolved"},
                    ),
                )
                tx_statuses = sorted([s1.status_code, s2.status_code])
                ctx.assert_true(
                    all(s == 200 for s in tx_statuses),
                    f"expected both valid transitions to serialize cleanly, got {tx_statuses}",
                )
                final_status = await conn.fetchval(
                    "SELECT status FROM tickets WHERE id = $1",
                    UUID(race_ticket_id),
                )
                ctx.assert_true(
                    final_status in ("in_progress", "resolved"),
                    f"unexpected final status: {final_status}",
                )
                return f"tag_race={tag_statuses}(rows=1), tx_race={tx_statuses}(final={final_status})"

            async def check_parallel_webhook_retry_and_skip_locked() -> str:
                # Race 1: two simultaneous manual retries on the same failed delivery.
                await conn.execute(
                    "UPDATE webhook_deliveries SET status = 'failed', "
                    "last_status_code = 500 WHERE id = $1",
                    UUID(delivery_id),
                )
                r1, r2 = await asyncio.gather(
                    client.post(
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}"
                        f"/deliveries/{delivery_id}/retry",
                        headers=_auth_header(users["admin_a"]["access"]),
                    ),
                    client.post(
                        f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}"
                        f"/deliveries/{delivery_id}/retry",
                        headers=_auth_header(users["admin_a"]["access"]),
                    ),
                )
                retry_statuses = sorted([r1.status_code, r2.status_code])
                ctx.assert_true(
                    retry_statuses == [202, 409],
                    f"expected [202, 409] on parallel retry, got {retry_statuses}",
                )

                # Race 2: two workers executing FOR UPDATE SKIP LOCKED on the same pending delivery.
                c1 = await asyncpg.connect(_to_asyncpg_dsn(settings.database_url))
                c2 = await asyncpg.connect(_to_asyncpg_dsn(settings.database_url))
                try:
                    tx1 = c1.transaction()
                    tx2 = c2.transaction()
                    await tx1.start()
                    await tx2.start()
                    try:
                        claim1 = await c1.fetchval(
                            """
                            SELECT id FROM webhook_deliveries
                            WHERE id = $1 AND status IN ('pending', 'retrying')
                            FOR UPDATE SKIP LOCKED
                            """,
                            UUID(delivery_id),
                        )
                        claim2 = await c2.fetchval(
                            """
                            SELECT id FROM webhook_deliveries
                            WHERE id = $1 AND status IN ('pending', 'retrying')
                            FOR UPDATE SKIP LOCKED
                            """,
                            UUID(delivery_id),
                        )
                        ctx.assert_true(
                            claim1 == UUID(delivery_id) and claim2 is None,
                            f"SKIP LOCKED failed: claim1={claim1}, claim2={claim2}",
                        )
                    finally:
                        await tx2.rollback()
                        await tx1.rollback()
                finally:
                    await c2.close()
                    await c1.close()

                # Now deactivate webhook A1 & verify retry on inactive webhook returns 409.
                del_wh = await client.delete(
                    f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(del_wh, 204, "deactivate webhook A1")
                await conn.execute(
                    "UPDATE webhook_deliveries SET status = 'failed' WHERE id = $1",
                    UUID(delivery_id),
                )
                retry_inactive = await client.post(
                    f"/api/v1/organizations/{org_a_id}/webhooks/{webhook_id}"
                    f"/deliveries/{delivery_id}/retry",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(retry_inactive, 409, "cannot retry inactive webhook")
                return f"parallel_retry={retry_statuses}, skip_locked=(claimed, None)"

            async def check_parallel_sla_breach_checker() -> str:
                # Create an overdue ticket and a webhook subscribed to ticket.sla_breached.
                past = datetime.now(UTC) - timedelta(hours=6)
                overdue_ticket_id = uuid4()
                sla_high_id = await conn.fetchval(
                    "SELECT id FROM sla_policies WHERE organization_id = $1 "
                    "AND priority = 'high'",
                    UUID(org_a_id),
                )
                await conn.execute(
                    """
                    INSERT INTO tickets (
                        id, organization_id, created_by, title, description,
                        status, priority, sla_policy_id,
                        first_response_due_at, resolution_due_at
                    ) VALUES ($1, $2, $3, 'SLA Race Ticket', 'Overdue', 'open', 'high', $4, $5, $5)
                    """,
                    overdue_ticket_id,
                    UUID(org_a_id),
                    UUID(users["cust_a1"]["id"]),
                    sla_high_id,
                    past,
                )
                sla_wh_id = uuid4()
                await conn.execute(
                    """
                    INSERT INTO webhook_endpoints (
                        id, organization_id, url, event_types, secret_encrypted, is_active
                    ) VALUES ($1, $2, $3, $4, 'encrypted-placeholder', true)
                    """,
                    sla_wh_id,
                    UUID(org_a_id),
                    f"{WEBHOOK_TEST_URL}-sla",
                    ["ticket.sla_breached"],
                )

                temp_engine = create_async_engine(
                    settings.database_url,
                    poolclass=NullPool,
                    echo=False,
                )
                temp_factory = async_sessionmaker(
                    bind=temp_engine,
                    class_=AsyncSession,
                    expire_on_commit=False,
                )
                original_factory = tasks.async_session_factory
                dispatched: list[UUID] = []

                class FakeDispatcher:
                    async def enqueue_webhook_delivery(self, delivery_id: UUID) -> None:
                        dispatched.append(delivery_id)

                tasks.async_session_factory = temp_factory
                try:
                    with patch.object(tasks, "TaskiqJobDispatcher", FakeDispatcher):
                        await asyncio.gather(
                            tasks.check_sla_breaches(),
                            tasks.check_sla_breaches(),
                        )
                finally:
                    tasks.async_session_factory = original_factory
                    await temp_engine.dispose()

                breaches = await conn.fetchval(
                    "SELECT count(*) FROM sla_breaches WHERE ticket_id = $1",
                    overdue_ticket_id,
                )
                events = await conn.fetchval(
                    "SELECT count(*) FROM ticket_events "
                    "WHERE ticket_id = $1 AND event_type = 'ticket.sla_breached'",
                    overdue_ticket_id,
                )
                deliveries = await conn.fetchval(
                    "SELECT count(*) FROM webhook_deliveries WHERE webhook_endpoint_id = $1",
                    sla_wh_id,
                )
                ctx.assert_true(breaches == 2, f"expected 2 breaches, got {breaches}")
                ctx.assert_true(events == 2, f"expected 2 events, got {events}")
                ctx.assert_true(
                    deliveries == 2, f"expected 2 deliveries, got {deliveries}"
                )
                return f"breaches={breaches}, events={events}, deliveries={deliveries}"

            await _run_check(
                ctx,
                "Parallel refresh-token rotation (FOR UPDATE)",
                check_parallel_refresh_rotation(),
            )
            await _run_check(
                ctx,
                "Parallel duplicate organization slug creation",
                check_parallel_duplicate_org_slug(),
            )
            await _run_check(
                ctx,
                "Parallel duplicate member add & mutual last-admin demotion",
                check_parallel_duplicate_member_and_last_admin(),
            )
            await _run_check(
                ctx,
                "Parallel tag attach & conflicting status transitions",
                check_parallel_tag_and_status_transitions(),
            )
            await _run_check(
                ctx,
                "Parallel manual webhook retry & FOR UPDATE SKIP LOCKED claim",
                check_parallel_webhook_retry_and_skip_locked(),
            )
            await _run_check(
                ctx,
                "Parallel check_sla_breaches() idempotency",
                check_parallel_sla_breach_checker(),
            )

            # ================================================================
            # STAGE 11: SOFT DELETE & AUDIT VERIFICATION
            # ================================================================
            ctx.start_stage(
                11,
                "Soft Delete & Audit Trail",
                "Verify RBAC on delete, 404 after delete, deleted_at persistence, and ticket.deleted audit event.",
            )

            async def check_soft_delete() -> str:
                agent_del = await client.delete(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                    headers=_auth_header(users["agent_a"]["access"]),
                )
                ctx.assert_status(agent_del, 403, "agent cannot delete ticket")

                admin_del = await client.delete(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(admin_del, 204, "admin soft-deletes ticket")

                after_del = await client.get(
                    f"/api/v1/organizations/{org_a_id}/tickets/{ticket_id}",
                    headers=_auth_header(users["admin_a"]["access"]),
                )
                ctx.assert_status(after_del, 404, "deleted ticket returns 404")

                deleted_at = await conn.fetchval(
                    "SELECT deleted_at FROM tickets WHERE id = $1",
                    UUID(ticket_id),
                )
                ctx.assert_true(deleted_at is not None, "deleted_at persisted in DB")

                del_event = await conn.fetchval(
                    "SELECT count(*) FROM ticket_events "
                    "WHERE ticket_id = $1 AND event_type = 'ticket.deleted'",
                    UUID(ticket_id),
                )
                ctx.assert_true(del_event == 1, "ticket.deleted event persisted")
                return "agent=403, admin=204, get=404, deleted_at & event persisted"

            await _run_check(
                ctx,
                "RBAC soft delete & DB audit event",
                check_soft_delete(),
            )
    except httpx.ConnectError as exc:
        print(
            f"\nERROR: Could not connect to {ctx.base_url} ({exc}).\n"
            "Start the API server first:\n"
            "  uv run fastapi dev app/main.py"
        )
        return 2
    finally:
        if not keep_data:
            await _cleanup(ctx, conn, cache_redis, broker_redis)
        await cache_redis.aclose()
        await broker_redis.aclose()
        await conn.close()

    # ========================================================================
    # FINAL EXECUTION REPORT
    # ========================================================================
    passed_count = sum(1 for r in ctx.results if r.passed)
    failed_count = len(ctx.results) - passed_count
    total_ms = round(sum(r.duration_ms for r in ctx.results), 1)

    print("\n" + "=" * 76)
    print("STAGE-BY-STAGE SUMMARY")
    print("-" * 76)
    for stage_name in ctx.stage_names:
        stage_results = [r for r in ctx.results if r.stage == stage_name]
        s_pass = sum(1 for r in stage_results if r.passed)
        s_fail = len(stage_results) - s_pass
        s_ms = round(sum(r.duration_ms for r in stage_results), 1)
        state = "OK  " if s_fail == 0 else "FAIL"
        print(
            f"  [{state}] {stage_name:<52} {s_pass}/{len(stage_results)}  ({s_ms} ms)"
        )

    print("-" * 76)
    print(
        f"TOTAL: {len(ctx.results)} checks  |  "
        f"PASSED: {passed_count}  |  FAILED: {failed_count}  |  TIME: {total_ms} ms"
    )
    print("=" * 76)

    if failed_count:
        print("\nFailed checks:")
        for r in ctx.results:
            if not r.passed:
                print(f"  - {r.stage} :: {r.name} -> {r.detail}")
        return 1

    print("All end-to-end, multi-tenancy, and concurrency checks passed.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PulseDesk E2E tests.")
    parser.add_argument(
        "--base-url",
        default="http://localhost:8000",
        help="Running PulseDesk API base URL (default: http://localhost:8000)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="Per-request HTTP timeout in seconds (default: 15.0)",
    )
    parser.add_argument(
        "--keep-data",
        action="store_true",
        help="Keep created test rows in PostgreSQL and Redis after the run.",
    )
    args = parser.parse_args()
    return asyncio.run(run_e2e(args.base_url, args.timeout, args.keep_data))


if __name__ == "__main__":
    raise SystemExit(main())
