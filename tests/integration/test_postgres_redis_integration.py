"""Real PostgreSQL, Redis, and middleware integration tests."""

import json
import logging
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.dependencies import get_redis_client
from app.api.exception_handlers import register_exception_handlers
from app.api.v1.router import api_router
from app.config import settings
from app.core.middleware import RequestLoggingMiddleware
from app.core.rate_limiter import RateLimiter
from app.core.security import create_access_token, hash_password
from app.db.models import (
    Organization,
    OrganizationMember,
    OrganizationRole,
    SLAPolicy,
    Tag,
    Ticket,
    TicketEvent,
    TicketPriority,
    TicketStatus,
    TicketTag,
    User,
    WebhookDelivery,
    WebhookEndpoint,
)
from app.db.session import get_db_session
from app.repositories.webhook_delivery import WebhookDeliveryRepository
from app.repositories.webhook_delivery_attempt import WebhookDeliveryAttemptRepository
from app.services.cache import CacheService
from app.services.webhook import WebhookService
from app.workers import tasks


def _make_test_app(
    session_factory: async_sessionmaker[AsyncSession],
    redis_client: Redis,
) -> FastAPI:
    """Create a real FastAPI app wired to real PostgreSQL and Redis."""
    app = FastAPI()
    app.add_middleware(RequestLoggingMiddleware)
    register_exception_handlers(app)
    app.include_router(api_router)
    app.state.redis = redis_client

    async def override_get_db_session() -> AsyncGenerator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_get_db_session
    app.dependency_overrides[get_redis_client] = lambda: redis_client
    return app


async def _seed_org_with_sla(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    name: str,
    slug: str,
) -> tuple[Organization, dict[TicketPriority, SLAPolicy]]:
    """Persist an organization with default HIGH and NORMAL SLA policies."""
    async with session_factory() as session, session.begin():
        org = Organization(name=name, slug=slug)
        session.add(org)
        await session.flush()

        high_sla = SLAPolicy(
            organization_id=org.id,
            priority=TicketPriority.HIGH,
            first_response_minutes=30,
            resolution_minutes=240,
        )
        normal_sla = SLAPolicy(
            organization_id=org.id,
            priority=TicketPriority.NORMAL,
            first_response_minutes=120,
            resolution_minutes=1440,
        )
        session.add_all([high_sla, normal_sla])
        await session.flush()
        return org, {
            TicketPriority.HIGH: high_sla,
            TicketPriority.NORMAL: normal_sla,
        }


async def _seed_user_and_member(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    email: str,
    org_id: UUID,
    role: OrganizationRole,
    password: str = "StrongPassword123",
) -> User:
    """Persist a user and add them to an organization with the given role."""
    async with session_factory() as session, session.begin():
        user = User(
            email=email,
            password_hash=hash_password(password),
            full_name=email.split("@", 1)[0],
            is_active=True,
        )
        session.add(user)
        await session.flush()

        session.add(
            OrganizationMember(
                organization_id=org_id,
                user_id=user.id,
                role=role,
            )
        )
        await session.flush()
        return user


# ======================================================================
# SCHEMA, ENUMS, CONSTRAINTS & PARTIAL INDEXES
# ======================================================================


@pytest.mark.asyncio
async def test_migrations_align_enums_checks_and_partial_sla_indexes(
    pg_session: AsyncSession,
) -> None:
    """Verify lowercase enums/CHECK constraints and partial SLA indexes exist."""
    enum_rows = await pg_session.execute(
        text(
            """
            SELECT e.enumlabel
            FROM pg_type t
            JOIN pg_enum e ON t.oid = e.enumtypid
            WHERE t.typname = 'organization_role'
            ORDER BY e.enumsortorder
            """
        )
    )
    assert [row[0] for row in enum_rows.all()] == ["admin", "agent", "customer"]

    check_rows = await pg_session.execute(
        text(
            """
            SELECT conname
            FROM pg_constraint
            WHERE contype = 'c'
              AND connamespace = 'public'::regnamespace
            """
        )
    )
    check_names = {row[0] for row in check_rows.all()}
    assert {
        "ck_sla_policy_priority",
        "ck_ticket_status",
        "ck_ticket_priority",
        "ck_webhook_delivery_status",
    }.issubset(check_names)

    index_rows = await pg_session.execute(
        text(
            """
            SELECT indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = 'public'
              AND tablename = 'tickets'
              AND indexname IN (
                  'ix_tickets_resolution_due',
                  'ix_tickets_first_response_due'
              )
            """
        )
    )
    indexes = {row[0]: row[1] for row in index_rows.all()}
    assert "ix_tickets_resolution_due" in indexes
    assert "ix_tickets_first_response_due" in indexes
    assert "WHERE" in indexes["ix_tickets_resolution_due"]
    assert "WHERE" in indexes["ix_tickets_first_response_due"]


@pytest.mark.asyncio
async def test_database_rejects_uppercase_enum_and_cross_tenant_ticket_tag(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """PostgreSQL itself enforces lowercase status/priority and composite FKs."""
    org_a, sla_a = await _seed_org_with_sla(
        pg_session_factory, name="Org A", slug=f"org-a-{uuid4().hex[:8]}"
    )
    org_b, _ = await _seed_org_with_sla(
        pg_session_factory, name="Org B", slug=f"org-b-{uuid4().hex[:8]}"
    )
    customer_a = await _seed_user_and_member(
        pg_session_factory,
        email=f"cust-a-{uuid4().hex[:8]}@example.com",
        org_id=org_a.id,
        role=OrganizationRole.CUSTOMER,
    )

    # Uppercase ticket status must be rejected by ck_ticket_status.
    with pytest.raises(IntegrityError):
        async with pg_session_factory() as session, session.begin():
            await session.execute(
                text(
                    """
                    INSERT INTO tickets (
                        id, organization_id, created_by, title, description,
                        status, priority, sla_policy_id
                    ) VALUES (
                        :id, :org_id, :created_by, 'Test', 'Desc',
                        'OPEN', 'normal', :sla_id
                    )
                    """
                ),
                {
                    "id": uuid4(),
                    "org_id": org_a.id,
                    "created_by": customer_a.id,
                    "sla_id": sla_a[TicketPriority.NORMAL].id,
                },
            )

    # Composite FK must reject linking a ticket from Org A to a tag from Org B.
    async with pg_session_factory() as session, session.begin():
        ticket_a = Ticket(
            organization_id=org_a.id,
            created_by=customer_a.id,
            title="Org A ticket",
            description="Details",
            priority=TicketPriority.NORMAL,
            sla_policy_id=sla_a[TicketPriority.NORMAL].id,
        )
        tag_b = Tag(organization_id=org_b.id, name="billing")
        session.add_all([ticket_a, tag_b])
        await session.flush()
        ticket_a_id = ticket_a.id
        tag_b_id = tag_b.id

    with pytest.raises(IntegrityError):
        async with pg_session_factory() as session, session.begin():
            session.add(
                TicketTag(
                    organization_id=org_a.id,
                    ticket_id=ticket_a_id,
                    tag_id=tag_b_id,
                )
            )
            await session.flush()


# ======================================================================
# AUTHENTICATION, ROTATION & REUSE DETECTION
# ======================================================================


@pytest.mark.asyncio
async def test_refresh_token_rotation_and_reuse_revokes_family(
    pg_session_factory: async_sessionmaker[AsyncSession],
    redis_cache_client: Redis,
) -> None:
    """Replaying a rotated refresh token revokes the entire token family."""
    app = _make_test_app(pg_session_factory, redis_cache_client)
    email = f"auth-{uuid4().hex[:8]}@example.com"
    login_key = f"rate_limit:login:127.0.0.1:{email}"

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            reg_res = await client.post(
                "/api/v1/auth/register",
                json={
                    "email": email,
                    "password": "StrongPassword123",
                    "full_name": "Auth Tester",
                },
            )
            assert reg_res.status_code == 201
            original_refresh = reg_res.json()["refresh_token"]

            rot_res = await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": original_refresh},
            )
            assert rot_res.status_code == 200
            rotated_refresh = rot_res.json()["refresh_token"]
            assert rotated_refresh != original_refresh

            # Replaying the already-rotated token must revoke the whole family.
            replay_res = await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": original_refresh},
            )
            assert replay_res.status_code == 401
            assert replay_res.json()["error"]["code"] == "REFRESH_TOKEN_REUSE_DETECTED"

            # Even the newer legitimate token from the same family is now revoked.
            revoked_res = await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": rotated_refresh},
            )
            assert revoked_res.status_code == 401
    finally:
        await redis_cache_client.delete(login_key)


# ======================================================================
# TENANT ISOLATION, RBAC, FULL-TEXT SEARCH & REQUEST LOGGING
# ======================================================================


@pytest.mark.asyncio
async def test_tenant_isolation_rbac_search_and_request_logging(
    pg_session_factory: async_sessionmaker[AsyncSession],
    redis_cache_client: Redis,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify 404 cross-tenant, 404 customer scope, 403 RBAC, FTS, and JSON logs."""
    org_a, _ = await _seed_org_with_sla(
        pg_session_factory, name="Org A", slug=f"iso-a-{uuid4().hex[:8]}"
    )
    org_b, _ = await _seed_org_with_sla(
        pg_session_factory, name="Org B", slug=f"iso-b-{uuid4().hex[:8]}"
    )

    cust_a1 = await _seed_user_and_member(
        pg_session_factory,
        email=f"ca1-{uuid4().hex[:8]}@example.com",
        org_id=org_a.id,
        role=OrganizationRole.CUSTOMER,
    )
    cust_a2 = await _seed_user_and_member(
        pg_session_factory,
        email=f"ca2-{uuid4().hex[:8]}@example.com",
        org_id=org_a.id,
        role=OrganizationRole.CUSTOMER,
    )
    agent_a = await _seed_user_and_member(
        pg_session_factory,
        email=f"aga-{uuid4().hex[:8]}@example.com",
        org_id=org_a.id,
        role=OrganizationRole.AGENT,
    )
    user_b = await _seed_user_and_member(
        pg_session_factory,
        email=f"ub-{uuid4().hex[:8]}@example.com",
        org_id=org_b.id,
        role=OrganizationRole.ADMIN,
    )

    app = _make_test_app(pg_session_factory, redis_cache_client)
    caplog.set_level(logging.INFO, logger="app.request")

    token_ca1 = create_access_token(cust_a1.id)
    token_ca2 = create_access_token(cust_a2.id)
    token_aga = create_access_token(agent_a.id)
    token_ub = create_access_token(user_b.id)

    keys_to_clean = [
        f"rate_limit:user:{u.id}" for u in (cust_a1, cust_a2, agent_a, user_b)
    ] + [
        CacheService.organization_version_key(org_a.id),
        CacheService.organization_version_key(org_b.id),
    ]

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Customer A1 creates a ticket.
            create_res = await client.post(
                f"/api/v1/organizations/{org_a.id}/tickets",
                headers={
                    "Authorization": f"Bearer {token_ca1}",
                    "X-Request-ID": "req-integration-123",
                },
                json={
                    "title": "Payment deducted but order missing",
                    "description": "Stripe charge succeeded with no invoice.",
                    "priority": "high",
                },
            )
            assert create_res.status_code == 201
            assert create_res.headers["x-request-id"] == "req-integration-123"
            ticket_id = create_res.json()["id"]
            assert create_res.json()["first_response_due_at"] is not None

            # Verify structured request log record captured required fields.
            matching_logs = [
                r
                for r in caplog.records
                if getattr(r, "request_id", None) == "req-integration-123"
            ]
            assert len(matching_logs) == 1
            log_record = matching_logs[0]
            assert getattr(log_record, "method", None) == "POST"
            assert getattr(log_record, "status_code", None) == 201
            assert getattr(log_record, "user_id", None) == str(cust_a1.id)
            assert getattr(log_record, "organization_id", None) == str(org_a.id)
            assert isinstance(getattr(log_record, "latency_ms", None), float)

            # Formatter produces valid single-line JSON.
            from app.core.logging import JsonFormatter

            formatted = json.loads(JsonFormatter().format(log_record))
            assert formatted["request_id"] == "req-integration-123"
            assert formatted["organization_id"] == str(org_a.id)

            # Cross-tenant Org B user gets 404.
            cross_res = await client.get(
                f"/api/v1/organizations/{org_a.id}/tickets/{ticket_id}",
                headers={"Authorization": f"Bearer {token_ub}"},
            )
            assert cross_res.status_code == 404

            # Same-org second customer gets 404.
            other_cust_res = await client.get(
                f"/api/v1/organizations/{org_a.id}/tickets/{ticket_id}",
                headers={"Authorization": f"Bearer {token_ca2}"},
            )
            assert other_cust_res.status_code == 404

            # Agent gets 403 on admin-only delete and SLA policy update.
            del_res = await client.delete(
                f"/api/v1/organizations/{org_a.id}/tickets/{ticket_id}",
                headers={"Authorization": f"Bearer {token_aga}"},
            )
            assert del_res.status_code == 403

            sla_res = await client.patch(
                f"/api/v1/organizations/{org_a.id}/sla-policies/high",
                headers={"Authorization": f"Bearer {token_aga}"},
                json={"first_response_minutes": 15},
            )
            assert sla_res.status_code == 403

            # Agent comment sets first_response_at and is searchable via FTS.
            comment_res = await client.post(
                f"/api/v1/organizations/{org_a.id}/tickets/{ticket_id}/comments",
                headers={"Authorization": f"Bearer {token_aga}"},
                json={"body": "Escalated to reconciliation engineering team."},
            )
            assert comment_res.status_code == 201

            ticket_res = await client.get(
                f"/api/v1/organizations/{org_a.id}/tickets/{ticket_id}",
                headers={"Authorization": f"Bearer {token_aga}"},
            )
            assert ticket_res.status_code == 200
            assert ticket_res.json()["first_response_at"] is not None

            search_res = await client.get(
                f"/api/v1/organizations/{org_a.id}/tickets?q=reconciliation",
                headers={"Authorization": f"Bearer {token_aga}"},
            )
            assert search_res.status_code == 200
            assert search_res.json()["total"] == 1
            assert search_res.json()["items"][0]["id"] == ticket_id
    finally:
        await redis_cache_client.delete(*keys_to_clean)


# ======================================================================
# SLA BREACH IDEMPOTENCY, SWEEPER RECOVERY & TERMINAL FAILURE
# ======================================================================


@pytest.mark.asyncio
async def test_sla_breach_check_is_idempotent_on_real_postgres(
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Running check_sla_breaches twice records each breach, event & delivery once."""
    org, sla_map = await _seed_org_with_sla(
        pg_session_factory, name="SLA Org", slug=f"sla-{uuid4().hex[:8]}"
    )
    customer = await _seed_user_and_member(
        pg_session_factory,
        email=f"sla-c-{uuid4().hex[:8]}@example.com",
        org_id=org.id,
        role=OrganizationRole.CUSTOMER,
    )

    past = datetime.now(UTC) - timedelta(hours=5)
    async with pg_session_factory() as session, session.begin():
        ticket = Ticket(
            organization_id=org.id,
            created_by=customer.id,
            title="Overdue ticket",
            description="Past both SLA deadlines.",
            status=TicketStatus.OPEN,
            priority=TicketPriority.HIGH,
            sla_policy_id=sla_map[TicketPriority.HIGH].id,
            first_response_due_at=past,
            resolution_due_at=past,
        )
        endpoint = WebhookEndpoint(
            organization_id=org.id,
            url="https://hooks.example.com/sla",
            event_types=["ticket.sla_breached"],
            secret_encrypted="encrypted-placeholder",
            is_active=True,
        )
        session.add_all([ticket, endpoint])
        await session.flush()

    dispatched: list[UUID] = []

    class FakeDispatcher:
        async def enqueue_webhook_delivery(self, delivery_id: UUID) -> None:
            dispatched.append(delivery_id)

    monkeypatch.setattr(tasks, "async_session_factory", pg_session_factory)
    monkeypatch.setattr(tasks, "TaskiqJobDispatcher", FakeDispatcher)

    await tasks.check_sla_breaches()
    await tasks.check_sla_breaches()

    async with pg_session_factory() as session:
        breaches = (
            (
                await session.execute(
                    text("SELECT breach_type FROM sla_breaches ORDER BY breach_type")
                )
            )
            .scalars()
            .all()
        )
        events = (
            (
                await session.execute(
                    text(
                        "SELECT id FROM ticket_events "
                        "WHERE event_type = 'ticket.sla_breached'"
                    )
                )
            )
            .scalars()
            .all()
        )
        deliveries = (
            (await session.execute(text("SELECT id FROM webhook_deliveries")))
            .scalars()
            .all()
        )

    assert breaches == ["first_response", "resolution"]
    assert len(events) == 2
    assert len(deliveries) == 2
    assert len(dispatched) == 2


@pytest.mark.asyncio
async def test_sweeper_recovers_stuck_delivery_and_terminal_failure_persists(
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sweeper re-enqueues lost deliveries and send_webhook writes failed on exhaustion."""
    test_key = Fernet.generate_key().decode("utf-8")
    monkeypatch.setattr(
        settings,
        "webhook_secret_encryption_key",
        SecretStr(test_key),
    )

    org, sla_map = await _seed_org_with_sla(
        pg_session_factory, name="WH Org", slug=f"wh-{uuid4().hex[:8]}"
    )
    customer = await _seed_user_and_member(
        pg_session_factory,
        email=f"wh-c-{uuid4().hex[:8]}@example.com",
        org_id=org.id,
        role=OrganizationRole.CUSTOMER,
    )

    encrypted_secret = WebhookService._encrypt_secret("super-secret-value")
    old_time = datetime.now(UTC) - timedelta(minutes=5)

    async with pg_session_factory() as session, session.begin():
        ticket = Ticket(
            organization_id=org.id,
            created_by=customer.id,
            title="Webhook ticket",
            description="Trigger delivery.",
            priority=TicketPriority.NORMAL,
            sla_policy_id=sla_map[TicketPriority.NORMAL].id,
        )
        session.add(ticket)
        await session.flush()

        event = TicketEvent(
            organization_id=org.id,
            ticket_id=ticket.id,
            actor_id=customer.id,
            event_type="ticket.created",
            event_metadata={},
        )
        endpoint = WebhookEndpoint(
            organization_id=org.id,
            url="https://hooks.example.com/events",
            event_types=["ticket.created"],
            secret_encrypted=encrypted_secret,
            is_active=True,
        )
        session.add_all([event, endpoint])
        await session.flush()

        delivery = WebhookDelivery(
            organization_id=org.id,
            webhook_endpoint_id=endpoint.id,
            ticket_event_id=event.id,
            payload={"id": str(event.id), "event": "ticket.created"},
            status="pending",
            created_at=old_time,
        )
        session.add(delivery)
        await session.flush()
        delivery_id = delivery.id

    monkeypatch.setattr(tasks, "async_session_factory", pg_session_factory)

    enqueued_ids: list[str] = []

    async def fake_kiq(*, delivery_id: str) -> None:
        enqueued_ids.append(delivery_id)

    with patch.object(tasks.send_webhook, "kiq", side_effect=fake_kiq):
        await tasks.sweep_stuck_deliveries()

    assert enqueued_ids == [str(delivery_id)]

    # Simulate exhausting all MAX_WEBHOOK_ATTEMPTS with HTTP 500 responses.
    mock_response = MagicMock(spec=httpx.Response)
    mock_response.status_code = 500

    with (
        patch.object(
            tasks,
            "_validate_webhook_url",
            new_callable=AsyncMock,
            return_value="https://hooks.example.com/events",
        ),
        patch.object(
            tasks,
            "_send_webhook_request",
            new_callable=AsyncMock,
            return_value=mock_response,
        ),
    ):
        for _ in range(tasks.MAX_WEBHOOK_ATTEMPTS):
            await tasks.send_webhook(delivery_id=str(delivery_id))

    async with pg_session_factory() as session:
        stored_delivery = await WebhookDeliveryRepository(session).get_by_id(
            delivery_id=delivery_id,
            organization_id=org.id,
        )
        attempts = await WebhookDeliveryAttemptRepository(session).get_by_delivery(
            delivery_id=delivery_id,
        )

    assert stored_delivery is not None
    assert stored_delivery.status == "failed"
    assert stored_delivery.attempt_count == tasks.MAX_WEBHOOK_ATTEMPTS
    assert stored_delivery.last_status_code == 500
    assert len(attempts) == tasks.MAX_WEBHOOK_ATTEMPTS


# ======================================================================
# REAL REDIS CACHE ISOLATION & ATOMIC LUA RATE LIMITING
# ======================================================================


@pytest.mark.asyncio
async def test_redis_cache_isolation_and_version_invalidation(
    redis_cache_client: Redis,
) -> None:
    """Cache keys isolate tenants/scopes and INCR invalidates old entries."""
    cache = CacheService(redis_cache_client, ttl=30)
    org_a = uuid4()
    org_b = uuid4()
    user_1 = uuid4()
    query = {"page": 1, "limit": 20}

    key_a_all = await cache.build_ticket_list_key(
        org_a, scope="all", query_params=query
    )
    key_a_u1 = await cache.build_ticket_list_key(
        org_a, scope=f"user:{user_1}", query_params=query
    )
    key_b_all = await cache.build_ticket_list_key(
        org_b, scope="all", query_params=query
    )
    assert key_a_all is not None and key_a_u1 is not None and key_b_all is not None
    assert len({key_a_all, key_a_u1, key_b_all}) == 3

    try:
        assert await cache.set_json(key_a_all, {"items": ["a-ticket"]})
        assert await cache.get_json(key_a_all) == {"items": ["a-ticket"]}
        assert await cache.get_json(key_b_all) is None

        assert await cache.invalidate_organization(org_a)
        key_a_after = await cache.build_ticket_list_key(
            org_a, scope="all", query_params=query
        )
        assert key_a_after is not None
        assert key_a_after != key_a_all
        assert await cache.get_json(key_a_after) is None
    finally:
        await redis_cache_client.delete(
            key_a_all,
            key_a_u1,
            key_b_all,
            CacheService.organization_version_key(org_a),
            CacheService.organization_version_key(org_b),
        )


@pytest.mark.asyncio
async def test_redis_rate_limiter_enforces_limit_atomically(
    redis_cache_client: Redis,
) -> None:
    """Real Redis Lua script enforces per-bucket limits and returns Retry-After."""
    limiter = RateLimiter(redis_cache_client)
    bucket_a = f"rate_limit:test:{uuid4().hex}"
    bucket_b = f"rate_limit:test:{uuid4().hex}"

    try:
        d1 = await limiter.check(key=bucket_a, limit=2, window_seconds=10)
        d2 = await limiter.check(key=bucket_a, limit=2, window_seconds=10)
        d3 = await limiter.check(key=bucket_a, limit=2, window_seconds=10)
        other = await limiter.check(key=bucket_b, limit=2, window_seconds=10)

        assert d1.allowed is True and d1.remaining == 1
        assert d2.allowed is True and d2.remaining == 0
        assert d3.allowed is False and d3.retry_after >= 1
        assert other.allowed is True and other.remaining == 1
    finally:
        await redis_cache_client.delete(bucket_a, bucket_b)
