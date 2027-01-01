# PulseDesk

A production-style, multi-tenant customer support and ticket management backend built with **async FastAPI**, **PostgreSQL**, **Redis**, and **Taskiq (Redis Streams)**.

PulseDesk isolates every tenant both in the API layer (`/api/v1/organizations/{organization_id}/...`) and inside PostgreSQL via composite foreign keys, uses transactional outbox rows for reliable webhook delivery, and includes real PostgreSQL/Redis integration tests plus an 11-stage live end-to-end test suite.

---

## Features

- **Authentication & Security:** Argon2 password hashing (`pwdlib`), HS256 JWT access/refresh tokens (`pyjwt`), refresh-token rotation with token-family reuse detection, and logout revocation.
- **Multi-Tenancy & RBAC:** Explicit tenant scoping in every URL path; non-members and cross-tenant lookups return `404`, unauthorized roles return `403`. Roles: `admin`, `agent`, `customer`. Composite foreign keys enforce tenant boundaries inside PostgreSQL.
- **Ticket Lifecycle:** State-machine-enforced transitions (`open`, `in_progress`, `waiting_for_customer`, `resolved`, `closed`), admin-only reopen from `closed`, soft deletes (`deleted_at`), assignment validation, filtering, pagination (`limit` 1–100), and full audit history (`ticket_events`).
- **Full-Text Search:** PostgreSQL persisted `tsvector` columns + GIN indexes across ticket titles, descriptions, and comments (`websearch_to_tsquery`).
- **SLA Tracking:** Every new organization automatically receives default SLA policies (`high`: 30m / 4h, `normal`: 2h / 24h) in the same DB transaction. A scheduled Taskiq job checks overdue open tickets using partial indexes and records breaches idempotently (`ON CONFLICT DO NOTHING`).
- **Reliable Webhooks:** `MultiFernet`-encrypted signing secrets (returned once on creation), HMAC-SHA256 signatures over `"{timestamp}.{raw_body}"` with replay-protection timestamps, transactional outbox (`webhook_deliveries`), attempt history, `FOR UPDATE SKIP LOCKED` worker claims, scheduled stuck-delivery sweeper, and manual retry endpoint.
- **Redis Caching & Rate Limiting:** Versioned, tenant- and scope-isolated ticket-list caching invalidated via `INCR` post-commit (gracefully bypassed if Redis is down). Atomic Lua fixed-window rate limiting: authenticated API (`20/s` per user, fail-open) and login (`5/60s` per IP + email, fail-closed with `503`).
- **Observability:** Single-line structured JSON request logging with `X-Request-ID` propagation (`app/core/middleware.py`), liveness/readiness probes (PostgreSQL + cache Redis + broker Redis), and optional Sentry error tracking across API, worker, and scheduler (`send_default_pii=False`).

---

## Tech Stack

| Layer | Technology |
|---|---|
| Language & Tooling | Python 3.13+, `uv` (`pyproject.toml` + `uv.lock`) |
| API & Validation | FastAPI, Pydantic v2, `pydantic-settings`, Uvicorn |
| Database & Migrations | PostgreSQL 18 (Docker), SQLAlchemy 2.x (async), `asyncpg`, Alembic |
| Cache, Rate Limits & Queue | Redis 7 (DB 0: cache/rate limits, DB 1: Taskiq broker), Taskiq + `taskiq-redis` (`RedisStreamBroker`) |
| Auth & Crypto | `pwdlib[argon2]`, `pyjwt`, `cryptography` (`MultiFernet`) |
| HTTP Client & Monitoring | `httpx`, `sentry-sdk[fastapi]` |
| Testing & Quality | `pytest`, `pytest-asyncio`, `ruff`, `mypy` |

---

## Architecture

```mermaid
flowchart TD
    Client["Client (Web / Mobile / API)"] -->|HTTP / REST| API["FastAPI API<br/>(Logging, CORS, JWT, RBAC, Rate Limit)"]
    API -->|asyncpg / SQLAlchemy| PG["PostgreSQL<br/>(Source of Truth + Outbox + FTS)"]
    API -->|DB 0| RedisCache["Redis DB 0<br/>(Cache + Rate Limits)"]
    API -->|"JobDispatcher .kiq()"| RedisBroker["Redis DB 1<br/>(Taskiq Redis Streams, noeviction)"]
    Scheduler["Taskiq Scheduler<br/>(single instance)"] -->|Cron Enqueue| RedisBroker
    RedisBroker -->|Consume + Ack| Worker["Taskiq Worker<br/>(Webhooks, Sweeper, SLA Checks)"]
    Worker -->|Read / Write| PG
    Worker -->|Signed HTTPS POST| Ext["Customer Webhook Endpoints"]
```

- **Queue Isolation:** Services depend only on the `JobDispatcher` protocol (`app/services/dispatcher.py`). Only `app/workers/` imports Taskiq.
- **Redis Separation:** Cache/rate-limit keys live on `REDIS_CACHE_URL` (logical DB `0`). Taskiq streams live on `REDIS_BROKER_URL` (logical DB `1`, `--maxmemory-policy noeviction`). In production, use two separate Redis instances.

---

## Project Structure

```text
pulsedesk/
├── app/
│   ├── main.py                 # FastAPI app, lifespan, CORS, logging, health probes
│   ├── config.py               # Typed settings loaded from .env
│   ├── api/
│   │   ├── dependencies.py     # DB, Redis, cache, rate limiter, JWT & org-role deps
│   │   ├── exception_handlers.py
│   │   └── v1/                 # auth, organizations, tickets, comments, tags, sla, webhooks
│   ├── core/                   # security, rate_limiter, exceptions, logging, middleware
│   ├── db/
│   │   ├── base.py, session.py
│   │   └── models/             # 14 SQLAlchemy ORM models
│   ├── schemas/                # Pydantic request/response schemas
│   ├── repositories/           # Data-access layer (org-scoped SQLAlchemy queries)
│   ├── services/               # Business logic, cache service, JobDispatcher protocol
│   └── workers/                # broker.py, dispatcher.py, scheduler.py, tasks.py
├── migrations/                 # Async Alembic environment + versioned migrations
├── scripts/
│   └── clear_data.py           # Safe interactive DB/cache cleanup utility
├── tests/
│   ├── conftest.py             # Real pulsedesk_test DB bootstrap + Redis fixtures
│   ├── api/, core/, repositories/, schemas/, services/, workers/
│   ├── integration/            # Real PostgreSQL, Redis & Redis Streams broker tests
│   └── e2e_test.py             # Standalone 11-stage live HTTP E2E suite
├── docker-compose.yml          # Local PostgreSQL 18.6 + Redis 7
├── .env.example                # Environment variable template
├── pyproject.toml
└── uv.lock
```

---

## Local Setup

### 1. Prerequisites
- [uv](https://docs.astral.sh/uv/)
- Python `>=3.13`
- Docker Desktop (for PostgreSQL and Redis)

### 2. Install Dependencies
```bash
uv sync --locked
```

### 3. Configure `.env`
Copy `.env.example` to `.env` (git-ignored):

**PowerShell:**
```powershell
Copy-Item .env.example .env
```

**bash / zsh:**
```bash
cp .env.example .env
```

Template (`.env.example`):

```dotenv
# PostgreSQL connection string (localhost:5433 matches docker-compose.yml)
DATABASE_URL=postgresql+asyncpg://pulsedesk:pulsedesk@localhost:5433/pulsedesk

# Redis cache and rate limiting (logical DB 0)
REDIS_CACHE_URL=redis://localhost:6379/0

# Redis Taskiq broker (logical DB 1)
REDIS_BROKER_URL=redis://localhost:6379/1

# Taskiq broker selection: "redis" or "memory"
TASKIQ_BROKER=redis

# JWT signing secret (generate with secrets.token_urlsafe(32))
JWT_SECRET=

# Fernet key for encrypting webhook signing secrets at rest (generate with Fernet.generate_key())
WEBHOOK_SECRET_ENCRYPTION_KEY=

# Optional settings
ENVIRONMENT=development
SENTRY_DSN=
```

#### Generate Required Secret Keys

Generate `JWT_SECRET` (random URL-safe string for HS256 JWT signing):
```bash
uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
```
*(Alternative with OpenSSL: `openssl rand -hex 32`)*

Generate `WEBHOOK_SECRET_ENCRYPTION_KEY` (valid 32-byte URL-safe base64 Fernet key):
```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Paste both generated values into `.env` with no spaces around `=` (e.g., `JWT_SECRET=...` and `WEBHOOK_SECRET_ENCRYPTION_KEY=...`). Never commit `.env` or real secret values.

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `DATABASE_URL` | Yes | — | Async SQLAlchemy PostgreSQL DSN (`localhost:5433` matches `docker-compose.yml`) |
| `REDIS_CACHE_URL` | Yes | — | Redis URL for caching and rate limiting (DB `0`) |
| `REDIS_BROKER_URL` | Yes | — | Redis URL for Taskiq Streams broker (DB `1`) |
| `TASKIQ_BROKER` | No | `redis` | `redis` or `memory` (used in unit/in-process tests) |
| `JWT_SECRET` | Yes | — | Secret key for HS256 JWT signing |
| `WEBHOOK_SECRET_ENCRYPTION_KEY` | For webhooks | `None` | Fernet key encrypting webhook signing secrets at rest |
| `SENTRY_DSN` | No | `None` | Optional Sentry DSN (disabled when unset/empty) |
| `ENVIRONMENT` | No | `development` | Environment label (`development`, `staging`, `production`) |
| `RATE_LIMIT_PER_SECOND` | No | `20` | Authenticated per-user requests per second |
| `LOGIN_RATE_LIMIT_ATTEMPTS` | No | `5` | Max login attempts per IP + email per window |
| `LOGIN_RATE_LIMIT_WINDOW_SECONDS` | No | `60` | Login rate-limit window duration in seconds |

### 4. Start PostgreSQL & Redis
```bash
docker compose up postgres redis -d
docker compose ps
```

### 5. Run Database Migrations
```bash
uv run alembic upgrade head
```

Check current migration state:
```bash
uv run alembic current
uv run alembic heads
```

### 6. Run the Application Processes
Open separate terminals for each process:

```bash
# Terminal 1: FastAPI API server (Swagger docs at http://localhost:8000/docs)
uv run fastapi dev app/main.py

# Terminal 2: Taskiq worker (executes webhooks, sweeper, SLA checks)
uv run taskiq worker --ack-type when_executed app.workers.broker:broker app.workers.tasks

# Terminal 3: Taskiq scheduler (run exactly ONE instance per environment)
uv run taskiq scheduler app.workers.scheduler:scheduler app.workers.tasks
```

Stop infrastructure when done (named volumes preserve data):
```bash
docker compose down
```

---

## API Overview

Base prefix for versioned routes: `/api/v1` (interactive docs at `/docs`).

| Module | Endpoints |
|---|---|
| **Health** | `GET /health`, `GET /health/live`, `GET /health/ready` |
| **Auth** | `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout` |
| **Organizations** | `POST /organizations` *(auto-creates default SLA policies)*, `GET /organizations`, `GET /organizations/{org_id}` |
| **Members** | `GET /organizations/{org_id}/members`, `POST /organizations/{org_id}/members`, `PATCH /organizations/{org_id}/members/{user_id}` |
| **SLA Policies** | `GET /organizations/{org_id}/sla-policies`, `PATCH /organizations/{org_id}/sla-policies/{priority}` |
| **Tickets** | `GET /organizations/{org_id}/tickets`, `POST /organizations/{org_id}/tickets`, `GET/PATCH/DELETE /organizations/{org_id}/tickets/{ticket_id}`, `POST .../assign`, `GET .../events` |
| **Comments** | `POST /organizations/{org_id}/tickets/{ticket_id}/comments`, `GET /organizations/{org_id}/tickets/{ticket_id}/comments` |
| **Tags** | `POST /organizations/{org_id}/tickets/{ticket_id}/tags`, `DELETE /organizations/{org_id}/tickets/{ticket_id}/tags/{tag_id}` |
| **Webhooks** | `POST/GET /organizations/{org_id}/webhooks`, `PATCH/DELETE .../webhooks/{webhook_id}`, `GET .../deliveries`, `POST .../deliveries/{delivery_id}/retry` |

All errors follow a consistent envelope:
```json
{
  "error": {
    "code": "TICKET_NOT_FOUND",
    "message": "Ticket not found."
  }
}
```

Ticket list query parameters: `status`, `priority`, `assigned_to`, `created_from`, `created_to`, `tag`, `q` (full-text search), `page` (default `1`), `limit` (default `20`, max `100`).

---

## Testing

PulseDesk has **3 testing layers**:

1. **Unit & Mocked API Tests** (`tests/api/`, `tests/core/`, `tests/repositories/`, `tests/schemas/`, `tests/services/`, `tests/workers/`) — fast tests covering business logic, validation, permissions, state transitions, caching, rate limiting, and worker handlers.
2. **Real Infrastructure Integration Tests** (`tests/integration/`):
   - `test_postgres_redis_integration.py` — runs against real PostgreSQL (`pulsedesk_test`) and real Redis DB `0` (migrations, lowercase enums/CHECKs, partial SLA indexes, composite FK enforcement, refresh-token reuse revocation, cross-tenant `404` / RBAC `403`, FTS, SLA breach idempotency, sweeper recovery, terminal failure persistence, cache isolation, atomic Lua rate limiting).
   - `test_broker_integration.py` — marked `@pytest.mark.broker_integration`; tests real `RedisStreamBroker` dispatch via `TaskiqJobDispatcher` and consume/ack roundtrips against Redis DB `1`.
3. **Live End-to-End Test Suite** (`tests/e2e_test.py`) — standalone async script that drives real HTTP workflows against a running FastAPI server backed by live PostgreSQL and Redis.

### How `tests/conftest.py` Works
- Defaults `TASKIQ_BROKER=memory` before app imports (while honoring `TASKIQ_BROKER=redis` when running broker tests).
- Automatically creates the isolated `pulsedesk_test` database if missing and runs `alembic upgrade head` against it — **your dev database is never touched**.
- Uses `NullPool` engines per test and truncates tables with `TRUNCATE ... RESTART IDENTITY CASCADE` after each test.
- Cleans up only the Redis keys created by each test (never calls `FLUSHDB`).

### Run Unit + Real PostgreSQL & Redis Integration Tests
```bash
uv run pytest -m "not broker_integration"
```

### Run Real Redis Streams Broker Integration Tests
**PowerShell:**
```powershell
$env:TASKIQ_BROKER = "redis"
uv run pytest -m broker_integration -v
```

**bash / zsh:**
```bash
TASKIQ_BROKER=redis uv run pytest -m broker_integration -v
```

---

## End-to-End Testing (`tests/e2e_test.py`)

`tests/e2e_test.py` is a standalone script (it uses `main()` rather than `test_*` functions, so `pytest` will not collect it).

### How It Works
- Sends **real HTTP requests** (using a `RateLimitAwareClient` wrapper around `httpx.AsyncClient`) to a running FastAPI server.
  - Because the real `20 req/s` per-user Redis rate limiter stays enabled during E2E runs, `RateLimitAwareClient` automatically reads the `Retry-After` header and retries on `429` (plus retries transient stale keep-alive socket resets).
- Connects directly to **PostgreSQL** (`asyncpg`) and **both Redis databases** (`DB 0` and `DB 1`) to verify persisted side effects that HTTP responses alone cannot prove.
- Displays **numbered stage banners** (`[Stage 1/11]` … `[Stage 11/11]`), live `[PASS]` / `[FAIL]` lines with timings and details, and a final summary table.

### How It Tests Data & Multi-Tenancy
- Generates a unique `run_id` per run so every user email, org slug, search token, tag name, and `X-Request-ID` is isolated.
- Verifies **both** HTTP status/payloads **and** persisted database rows (e.g., auto-created SLA policies, `deleted_at`, `ticket.deleted` event, `sla_breaches` rows, `webhook_deliveries` outbox rows).
- Verifies **Redis side effects** (cache keys created on read, version counter `INCR` on mutation, cache scope isolation between two customers in the same org).
- Runs **direct PostgreSQL composite-FK tests** inside rolled-back transactions across all 7 cross-tenant relationships.
- Runs **true concurrency checks** with `asyncio.gather` and parallel `asyncpg` transactions (`FOR UPDATE` and `FOR UPDATE SKIP LOCKED`).
- **Automatic cleanup:** In a `finally` block (unless `--keep-data` is passed), it deletes only the rows created during that `run_id`, removes the matching `pulsedesk:cache:org:*` and `rate_limit:*` keys from Redis DB `0`, and deletes test stream entries from Redis DB `1`.

### All 11 E2E Stages (23 Checks)

| Stage | What It Verifies |
|---|---|
| 1/11 Health & Observability | `/health`, `/health/live`, `X-Request-ID` echo, `/health/ready` (DB + cache Redis + broker Redis) |
| 2/11 Authentication & Token Security | Invalid creds (`401`), `422` validation envelope, missing/bad JWT (`401`), registration, duplicate email (`409`), login, refresh rotation, reuse detection revoking family, logout |
| 3/11 Orgs, Members & Auto-SLA | Org A & B creation, duplicate slug (`409`), auto-created `high`/`normal` SLA policies in API + DB, member RBAC, last-admin guard (`409`), role updates |
| 4/11 SLA Policy RBAC & Updates | Agent `403`, customer read `200`, admin `PATCH` update persisted |
| 5/11 Tickets, Lifecycle & Cache | Customer-only create, SLA deadlines, cache miss/hit, full status state machine, admin-only reopen from `closed`, cache `INCR` invalidation, assign rules, filtering, `ticket_events` |
| 6/11 Comments & Full-Text Search | Customer comment leaves `first_response_at` empty, agent comment sets it, PostgreSQL FTS match/miss via comment body |
| 7/11 Tags Management | Customer `403`, attach, idempotent re-attach, `?tag=` filter, detach |
| 8/11 Webhooks & Outbox | RBAC (`403`), unsafe URL rejection, one-time secret masking, `PATCH`, outbox delivery persistence, retry `409` on pending & `202` on failed |
| 9/11 Multi-Tenancy & Composite FKs | All 23 cross-tenant read/write endpoints return `404`, 5 ID mix-ups return `404`, customer visibility & HTTP cache scope isolation, cross-tenant FTS isolation, 7/7 PostgreSQL composite FK violations |
| 10/11 Race Conditions & Concurrency | Parallel refresh rotation (`[200, 401]`), duplicate org slug (`[201, 409]`), duplicate member (`[201, 409]`), mutual last-admin demotion (`admins=1`), parallel tag attach & status transitions, parallel webhook retry (`[202, 409]`) & `FOR UPDATE SKIP LOCKED`, parallel `check_sla_breaches()` idempotency |
| 11/11 Soft Delete & Audit Trail | Agent `403`, admin `204`, subsequent `GET` returns `404`, DB confirms `deleted_at` and `ticket.deleted` event |

### Run the E2E Suite
```bash
# Terminal 1: Start the API server (with Docker PostgreSQL & Redis running)
uv run fastapi dev app/main.py

# Terminal 2: Run E2E tests (auto-cleans test data afterward)
uv run python tests/e2e_test.py
```

Useful options:
```bash
# Point at a deployed/remote URL
uv run python tests/e2e_test.py --base-url https://your-domain.com

# Adjust per-request timeout
uv run python tests/e2e_test.py --timeout 20

# Keep created test rows in PostgreSQL and Redis for manual inspection
uv run python tests/e2e_test.py --keep-data
```

---

## Database Cleanup Utility (`scripts/clear_data.py`)

A safe utility script to wipe all application data while preserving the database schema and `alembic_version`.

- Truncates all 14 data tables with `TRUNCATE TABLE ... RESTART IDENTITY CASCADE`.
- Displays target DB host/port/name (no password) and row counts before deleting.
- **Safety guards:**
  - Prompts you to type the database name to confirm (unless `--yes` is passed).
  - Refuses to run when `ENVIRONMENT=production` (unless `--force` is passed).
  - `--clear-redis-cache` deletes **only** `pulsedesk:cache:*` and `rate_limit:*` keys on `REDIS_CACHE_URL` — it never calls `FLUSHALL` and never touches broker Redis DB `1`.

### Commands
```bash
# Preview row counts (and Redis cache keys) without deleting anything
uv run python scripts/clear_data.py --dry-run

# Interactive wipe (asks you to type the DB name)
uv run python scripts/clear_data.py

# Non-interactive wipe of PostgreSQL + Redis cache/rate-limit keys
uv run python scripts/clear_data.py --yes --clear-redis-cache
```

---

## Code Quality Checks

```bash
# Lint
uv run ruff check .

# Check formatting
uv run ruff format --check .

# Static type checking
uv run mypy app

# Check lockfile sync with pyproject.toml
uv lock --check
```

---

## Current Status & Next Steps

- **Completed:** Core API, multi-tenant schema & migrations, Redis caching/rate limiting, Taskiq worker/scheduler tasks, structured JSON logging, Sentry wiring, broker Redis readiness check, auto-created default SLA policies, real PostgreSQL/Redis/broker integration tests, 11-stage E2E suite, DB cleanup script, and `.env.example`.
- **Not yet added:** Multi-stage `Dockerfile` / `.dockerignore`, full Compose stack (`api`, `worker`, `scheduler`, `migrate`), `Makefile`, GitHub Actions CI, load-test results, AWS deployment (EC2 + TLS + backups), and custom `httpx` DNS-pinning transport hardening.
