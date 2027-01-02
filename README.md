# PulseDesk

A production-style, multi-tenant customer support and ticket management REST API built with **async FastAPI**, **PostgreSQL**, **Redis**, and **Taskiq (Redis Streams)**.

PulseDesk isolates every tenant at both the API layer (`/api/v1/organizations/{organization_id}/...`) and the database layer (via 8 composite foreign keys in PostgreSQL). It delivers event webhooks reliably using a transactional outbox, tracks SLA breaches on a schedule, and ships with unit tests, real PostgreSQL/Redis integration tests, and an 11-stage live end-to-end test suite.

<a href="https://pulsedesk-api-1xqa.onrender.com" target="_blank" rel="noopener noreferrer"><strong>Live API</strong></a>
·
<a href="https://pulsedesk-api-1xqa.onrender.com/docs" target="_blank" rel="noopener noreferrer"><strong>Swagger Docs</strong></a>
·
<a href="https://drive.google.com/file/d/1BAXctprlmKYoxDJP8fC6fn9sYpAl98Pk/view?usp=sharing" target="_blank" rel="noopener noreferrer"><strong>Watch the Demo Video</strong></a>

---

## What Is PulseDesk?

PulseDesk is the backend engine behind a multi-company helpdesk platform (similar in core workflow to Zendesk, Freshdesk, or Intercom's ticketing layer).

Multiple organizations share a single PulseDesk deployment, while each organization's data remains strictly isolated from every other tenant. Users participate inside an organization under one of three roles:

- **Admins** manage organization members (with last-admin protection), SLA policies, webhook endpoints, failed-delivery retries, reopening `closed` tickets, and soft-deleting tickets.
- **Agents** view, update, assign, transition, comment on, and tag support tickets across the organization.
- **Customers** create support tickets, view only their own tickets and audit history, and reply with comments.

### Typical Workflow

1. A user registers or logs in and creates an **organization**. In a single transaction, PulseDesk makes the creator an `admin` and creates default `high` and `normal` SLA policies.
2. The admin invites **agents** and **customers**, optionally customizes SLA targets, and registers signed HTTPS **webhook endpoints**.
3. A customer submits a **ticket**. PulseDesk computes its SLA deadlines (`first_response_due_at`, `resolution_due_at`), logs a `ticket.created` event, and writes matching webhook outbox rows in the same database transaction.
4. Agents comment (automatically stamping `first_response_at` on the first agent/admin reply), tag, assign, search, and move the ticket through a validated status lifecycle (`open` → `in_progress` → `waiting_for_customer` → `resolved` → `closed`).
5. Background processes continuously detect overdue open tickets for **SLA breaches**, deliver **signed webhooks** with retries and jitter, and recover any stuck deliveries.

Because PulseDesk is designed as a production-style reference backend, it avoids common shortcuts: no cross-tenant data leaks, no lost webhook jobs when Redis restarts, no duplicate SLA breach alerts, and no mocked-only test confidence.

---

## Features

- **Authentication & Security:** Argon2 password hashing (`pwdlib`), HS256 JWT access tokens (`15m` default) and refresh tokens (`30d` default) via `pyjwt` with strict `type` validation, SHA-256-hashed refresh tokens in PostgreSQL, refresh-token rotation with token-family reuse detection, and logout revocation.
- **Multi-Tenancy & RBAC:** Every tenant resource is scoped under `/api/v1/organizations/{organization_id}/...`. Non-members and cross-tenant lookups return `404` (never leaking existence); unauthorized roles return `403`. Member updates include a last-admin guard (`409`). Inside PostgreSQL, 8 composite foreign keys block cross-tenant references even on direct SQL writes.
- **Ticket Lifecycle & Audit Trail:** Enforced status state machine (`open`, `in_progress`, `waiting_for_customer`, `resolved`, `closed`), admin-only reopen from `closed`, soft deletes (`deleted_at`), assignment validation (agents/admins only), automatic SLA recalculation on priority changes (relative to `created_at`), filtering, pagination (`limit` 1–100), and full audit history (`ticket_events`).
- **Comments, Tags & Full-Text Search:** Agent/admin comments set `first_response_at` once. Tags support idempotent attach and `?tag=` filtering. PostgreSQL persisted `tsvector` columns + GIN indexes power full-text search across ticket titles, descriptions, and comments (`websearch_to_tsquery`).
- **SLA Tracking:** New organizations automatically receive default SLA policies (`high`: 30m first response / 4h resolution; `normal`: 2h / 24h) in the same DB transaction. A scheduled Taskiq job checks overdue open tickets using partial indexes and records breaches idempotently (`ON CONFLICT DO NOTHING`).
- **Reliable Webhooks:** `MultiFernet`-wrapped Fernet encryption for signing secrets at rest (returned once on creation; currently one key in `.env`, structured for rotation), HMAC-SHA256 signatures over `"{timestamp}.{raw_body}"` with replay-protection timestamps, HTTPS/public-IP validation, transactional outbox (`webhook_deliveries`), attempt history, `FOR UPDATE SKIP LOCKED` worker claims, up to 6 attempts with backoff + jitter, every-2-minute stuck-delivery sweeper, soft deactivation (`DELETE` preserves history), and admin manual retry (`202 Accepted`).
- **Redis Caching & Rate Limiting:** Versioned, tenant- and scope-isolated ticket-list caching (`45s` TTL) invalidated via `INCR` post-commit (gracefully bypassed if Redis is down). Atomic Lua fixed-window rate limiting: authenticated API (`20/s` per user, fail-open) and login (`5/60s` per IP + email, fail-closed with `503`).
- **Observability:** Single-line structured JSON request logging with `X-Request-ID` propagation (`app/core/middleware.py`), liveness/readiness probes (PostgreSQL + cache Redis + broker Redis), and optional Sentry error tracking across API, worker, and scheduler (`send_default_pii=False`).

---

## Tech Stack

| Layer | Technology |
|---|---|
| Language & Tooling | Python 3.13+, `uv` (`pyproject.toml` + `uv.lock`) |
| API & Validation | FastAPI, Pydantic v2, `pydantic-settings`, Uvicorn |
| Database & Migrations | PostgreSQL 18 (Neon in production / Docker locally), SQLAlchemy 2.x (async), `asyncpg`, Alembic |
| Cache, Rate Limits & Queue | Redis (shared Upstash Redis in production; DB 0 cache/limits & DB 1 broker locally), Taskiq + `taskiq-redis` (`RedisStreamBroker`) |
| Auth & Crypto | `pwdlib[argon2]`, `pyjwt`, `cryptography` (`MultiFernet`) |
| HTTP Client & Monitoring | `httpx`, `sentry-sdk[fastapi]` |
| Deployment & CI | Render (multi-stage non-root `Dockerfile`), GitHub Actions (4-job CI) |
| Testing & Quality | `pytest` (761 tests), `pytest-asyncio`, 11-stage / 23-check E2E, `ruff`, `mypy` |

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

Paste both generated values into `.env` with no spaces around `=`. Never commit `.env` or real secret values.

#### Configuration Reference (`app/config.py`)

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `DATABASE_URL` | Yes | — | Pooled async SQLAlchemy PostgreSQL DSN (`localhost:5433` matches `docker-compose.yml`) |
| `DATABASE_URL_UNPOOLED` | In production | `None` | Direct PostgreSQL DSN used by Alembic migrations (required when `ENVIRONMENT=production`) |
| `REDIS_CACHE_URL` | Yes | — | Redis URL for caching and rate limiting (DB `0`) |
| `REDIS_BROKER_URL` | Yes | — | Redis URL for Taskiq Streams broker (DB `1`) |
| `TASKIQ_BROKER` | No | `redis` | `redis` or `memory` (used in unit/in-process tests) |
| `JWT_SECRET` | Yes | — | Secret key for HS256 JWT signing |
| `WEBHOOK_SECRET_ENCRYPTION_KEY` | For webhooks | `None` | Fernet key encrypting webhook signing secrets at rest |
| `SENTRY_DSN` | No | `None` | Optional Sentry DSN (disabled when unset/empty) |
| `ENVIRONMENT` | No | `development` | Environment label (`development`, `staging`, `production`) |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | `15` | JWT access-token lifetime in minutes |
| `REFRESH_TOKEN_EXPIRE_DAYS` | No | `30` | JWT refresh-token lifetime in days |
| `CORS_ALLOWED_ORIGINS` | No | `["http://localhost:3000", "http://localhost:5173"]` | Allowed browser origins (credentials disabled) |
| `RATE_LIMIT_PER_SECOND` | No | `20` | Authenticated per-user requests per window |
| `RATE_LIMIT_WINDOW_SECONDS` | No | `1` | Authenticated rate-limit window duration in seconds |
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
| **Health** | `GET /health/live` *(alias: `/health`, hidden from OpenAPI)*, `GET /health/ready` *(PostgreSQL + cache Redis + broker Redis)* |
| **Auth** | `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout` |
| **Organizations** | `POST /organizations` *(auto-creates default SLA policies)*, `GET /organizations`, `GET /organizations/{org_id}` |
| **Members** | `GET /organizations/{org_id}/members`, `POST /organizations/{org_id}/members`, `PATCH /organizations/{org_id}/members/{user_id}` *(last-admin guard)* |
| **SLA Policies** | `GET /organizations/{org_id}/sla-policies`, `PATCH /organizations/{org_id}/sla-policies/{priority}` |
| **Tickets** | `POST /organizations/{org_id}/tickets` *(customer-only)*, `GET /organizations/{org_id}/tickets`, `GET/PATCH/DELETE /organizations/{org_id}/tickets/{ticket_id}`, `POST .../assign`, `GET .../events` |
| **Comments** | `POST /organizations/{org_id}/tickets/{ticket_id}/comments`, `GET /organizations/{org_id}/tickets/{ticket_id}/comments` |
| **Tags** | `POST /organizations/{org_id}/tickets/{ticket_id}/tags`, `DELETE /organizations/{org_id}/tickets/{ticket_id}/tags/{tag_id}` |
| **Webhooks** | `POST/GET /organizations/{org_id}/webhooks`, `PATCH .../webhooks/{webhook_id}`, `DELETE .../webhooks/{webhook_id}` *(soft deactivation)*, `GET .../deliveries` *(optional `?status=`)*, `POST .../deliveries/{delivery_id}/retry` *(`202 Accepted`)* |

### Error Envelope
All application, validation, and HTTP errors follow a consistent JSON structure:
```json
{
  "error": {
    "code": "TICKET_NOT_FOUND",
    "message": "Ticket not found."
  }
}
```

### Ticket List Query Parameters
`GET /api/v1/organizations/{organization_id}/tickets` supports: `status`, `priority`, `assigned_to`, `created_from`, `created_to`, `tag`, `q` (full-text search, 1–200 chars), `page` (default `1`), and `limit` (default `20`, max `100`).

### Ticket Status Lifecycle
`PATCH .../tickets/{ticket_id}` routes status changes through `TicketService.change_ticket_status()`:

| Current Status | Allowed Next Statuses |
|---|---|
| `open` | `in_progress`, `resolved` |
| `in_progress` | `waiting_for_customer`, `resolved`, `open` |
| `waiting_for_customer` | `in_progress`, `resolved` |
| `resolved` | `closed`, `in_progress` *(reopen)* |
| `closed` | `in_progress` *(**admin-only** reopen)* |

Moving a ticket to `resolved` sets `resolved_at`; reopening clears it.

### Webhook & Audit Event Types
| Event Type | Trigger |
|---|---|
| `ticket.created` | Customer creates a new ticket |
| `ticket.updated` | Ticket fields updated (excluding priority-only change) |
| `ticket.priority_changed` | Ticket priority changed (also recalculates SLA deadlines from `created_at`) |
| `ticket.status_changed` | Status transitioned (except resolve/reopen) |
| `ticket.resolved` | Ticket moved to `resolved` |
| `ticket.reopened` | Ticket moved from `resolved` or `closed` back to `in_progress` |
| `ticket.assigned` | Ticket assigned or unassigned |
| `ticket.deleted` | Admin soft-deletes a ticket (`deleted_at` set) |
| `ticket.comment_added` | Comment posted on a ticket |
| `ticket.sla_breached` | Scheduled SLA check inserts a new `first_response` or `resolution` breach |

---

## Architecture

### System Overview

```mermaid
flowchart TD
    Client["Client (Web / Mobile / API)"] -->|"HTTPS / REST + Bearer JWT"| API["FastAPI API Service"]

    subgraph APILayer["API Layer (app/api + app/core)"]
        API --> MW["Middleware: JSON Logs + X-Request-ID + CORS"]
        MW --> Auth["Auth & RBAC: JWT + Org Membership (404 / 403)"]
        Auth --> Limiter["Rate Limiter (Lua, Redis DB 0)"]
    end

    Limiter -->|"asyncpg / SQLAlchemy"| PG["PostgreSQL 18 (Source of Truth)"]
    Limiter -->|"Cache GET/SET/INCR & Rate Limits"| Redis0["Redis DB 0 (REDIS_CACHE_URL)"]
    API -->|"Post-commit .kiq() via JobDispatcher"| Redis1["Redis DB 1 (Taskiq Streams, noeviction)"]

    subgraph PGDetails["Inside PostgreSQL 18"]
        PG --- PG1["14 ORM models + 8 composite tenant FKs"]
        PG --- PG2["Transactional outbox: webhook_deliveries"]
        PG --- PG3["GIN Full-Text Search (tickets + comments)"]
        PG --- PG4["Partial SLA indexes (open, non-deleted tickets)"]
    end

    subgraph Background["Background Processes (Taskiq)"]
        Scheduler["Taskiq Scheduler (single instance)"] -->|"*/2 min: sweep_stuck_deliveries"| Redis1
        Scheduler -->|"*/5 min: check_sla_breaches"| Redis1
        Redis1 -->|"Consume + Ack"| Worker["Taskiq Worker (when_executed)"]
    end

    Worker -->|"FOR UPDATE SKIP LOCKED / Read & Write"| PG
    Worker -->|"HTTPS POST + HMAC-SHA256 + Timestamp"| Ext["Customer Webhook Endpoints"]
```

- **Queue isolation:** Application services depend only on the `JobDispatcher` protocol (`app/services/dispatcher.py`). Only `app/workers/` imports Taskiq.
- **Redis topology (production vs. local):**
  - **Production (Render + Upstash):** Cache, rate limits, and Taskiq Streams share one Upstash Redis database using **separate client connections and separate stream keys**.
  - **Local / CI (Docker Compose & GitHub Actions):** Logical DB `0` handles caching and rate limiting; logical DB `1` handles Taskiq streams (`--appendonly yes`, `--maxmemory-policy noeviction`).
  - `/health/ready` dynamically detects whether `REDIS_CACHE_URL` and `REDIS_BROKER_URL` share the same database and returns safe non-secret role labels (`redis_shared`, `redis_cache_role`, `redis_broker_role`) without exposing URLs, hosts, or credentials.
- **Neon PostgreSQL TLS:** `app/db/connection.py` strips libpq-only query parameters (`sslmode`, `channel_binding`) for `asyncpg` and enables verified TLS (`ssl=True`) automatically for `*.neon.tech` hosts.

### Webhook Outbox, Retries, Sweeper & Manual Retry

```mermaid
flowchart LR
    Write["Ticket Mutation (Single DB TX)"] --> Outbox["Save ticket + event + webhook_deliveries (pending)"]
    Outbox --> Commit["DB Commit"]
    Commit --> Dispatch["Post-commit .kiq() to Redis DB 1"]
    Dispatch --> Claim["Worker claims row (FOR UPDATE SKIP LOCKED)"]
    Claim --> Send["Validate HTTPS/public IP + Sign HMAC-SHA256 + POST (10s timeout)"]

    Send -->|"2xx"| Done["status = delivered"]
    Send -->|"408 / 429 / 5xx / timeout (attempt < 6)"| Retry["status = retrying (backoff + jitter, max 3600s)"]
    Send -->|"Other 4xx / unsafe URL / attempt = 6"| Failed["status = failed"]

    Sweeper["Sweeper cron (*/2 min)"] -->|"Overdue >= 2 min (limit 100)"| Dispatch
    Retry -.->|"Due next_attempt_at"| Sweeper
    Outbox -.->|"Missed enqueue"| Sweeper

    Admin["Admin: POST .../retry"] -->|"FOR UPDATE (202 Accepted)"| Reset["status = pending (keeps attempt history)"]
    Failed -->|"Only failed rows (else 409)"| Admin
    Reset --> Dispatch
```

### Scheduled SLA Breach Check (Every 5 Minutes)

```mermaid
flowchart LR
    Cron["Scheduler cron (*/5 min)"] --> Scan["Query overdue open tickets via partial indexes"]
    Scan --> Check["Compare first_response_due_at & resolution_due_at"]
    Check --> Insert["INSERT sla_breaches ON CONFLICT DO NOTHING"]
    Insert -->|"Already exists"| Skip["Skip (no duplicate breach or alert)"]
    Insert -->|"New row inserted"| Event["Write ticket.sla_breached + outbox rows"]
    Event --> Commit["DB Commit"]
    Commit --> Enqueue["Enqueue send_webhook jobs (Redis DB 1)"]
```

---

## Core Backend Internals

### Redis Roles (Shared Upstash in Production vs. Split DBs Locally)

| Role | Env Variable | Policy / Purpose | If Redis Goes Down |
|---|---|---|---|
| **Cache & Rate Limits** | `REDIS_CACHE_URL` | **Ticket-list cache** (`45s` TTL, versioned keys) and **Lua rate limits** (`DB 0` locally, shared DB on Upstash) | Cache bypassed (reads hit PostgreSQL). API rate limit (`20/s`) **fails open**; login rate limit (`5/60s`) **fails closed (`503`)**. |
| **Taskiq Broker** | `REDIS_BROKER_URL` | **Taskiq `RedisStreamBroker`** job queue (`DB 1` locally with `noeviction`; separate stream key on shared Upstash Redis) | Jobs are **not lost** — webhook rows stay `pending` in PostgreSQL and the 2-minute sweeper re-enqueues them once Redis recovers. |

### Ticket-List Caching (`app/services/cache.py`)
- Keys follow: `pulsedesk:cache:org:{org_id}:v{version}:tickets:{scope}:{sha256(query)}`.
- `scope` is `all` for admins/agents and `user:{user_id}` for customers, so one customer never sees another's cached list.
- Any ticket, comment, or tag write calls `INCR pulsedesk:cache:org:{org_id}:version` **after** the DB commit. Old keys become unreachable immediately and expire via their `45s` TTL.

### Atomic Lua Rate Limiting (`app/core/rate_limiter.py`)
- A single atomic **Lua script** executes `INCR`, sets `EXPIRE` on the first hit, and reads `TTL` in one round trip (eliminating race conditions).
- Authenticated API: `20` requests per `1s` per user (fail-open).
- Login endpoint: `5` attempts per `60s` per IP + email (fail-closed with `503`).

### Taskiq Worker, Signatures & Retries (`app/workers/tasks.py`, `app/workers/broker.py`)
When a ticket changes (or an SLA breaches), the API writes a `webhook_deliveries` row (uniquely constrained on `(webhook_endpoint_id, ticket_event_id)`) in the **same PostgreSQL transaction**, commits, and only then dispatches `send_webhook.kiq()`.

Each worker execution:
1. Claims the row with `SELECT ... FOR UPDATE SKIP LOCKED` so two workers never process the same delivery simultaneously.
2. Re-validates the URL (`https://`, port `443`, no embedded credentials, resolves only to globally routable public IPs). *(Note: `httpx` performs its own DNS lookup on connect, so DNS pinning is listed under Next Steps.)*
3. Decrypts the signing secret (`MultiFernet` wrapper; currently loads `WEBHOOK_SECRET_ENCRYPTION_KEY`, structured for multi-key rotation).
4. Signs `"{timestamp}.{raw_body}"` with **HMAC-SHA256** and sends a `POST` (`10s` timeout, `follow_redirects=False`, `trust_env=False`) with headers:
   - `Content-Type: application/json`
   - `X-PulseDesk-Delivery-Id`
   - `X-PulseDesk-Timestamp`
   - `X-PulseDesk-Signature: sha256=<hex>`
5. Writes an audit row to `webhook_delivery_attempts` with response status, timing, and error details.

**Two retry layers:**
- **Webhook delivery retries (`send_webhook`):** Transient failures (`408`, `429`, `5xx`, timeouts, connection errors) are marked `retrying` with exponential backoff + jitter (`2^(attempt-1)` seconds, capped at `3600s`, jitter 50–100%). Maximum **`6` attempts** (1 initial + 5 retries). Permanent `4xx` errors or unsafe URLs go straight to `failed`.
- **Broker task retries (`SmartRetryMiddleware`):** Unexpected exceptions inside Redis-backed tasks retry up to **`3` times** (`5s` initial delay, exponential backoff with jitter, `max_delay_exponent=60`).

### Every-2-Minute Sweeper (`sweep_stuck_deliveries`)
- Runs on cron `*/2 * * * *` via the single **Taskiq scheduler** (`schedule_id: "sweep-stuck-webhook-deliveries"`).
- Finds up to **`100`** `pending` or `retrying` rows whose `COALESCE(next_attempt_at, created_at)` is at least **2 minutes old**.
- Catches deliveries missed after a worker crash, server restart, or Redis blip during post-commit dispatch.
- Closes its DB transaction first, then re-enqueues each ID via `send_webhook.kiq()` (one failed enqueue won't block the others).

### Manual Retry Endpoint (`202 Accepted`)
- **Endpoint:** `POST /api/v1/organizations/{org_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/retry` (admin-only).
- Locks the delivery row with `FOR UPDATE` so parallel retry clicks cannot double-enqueue.
- Rejects inactive webhooks and any delivery not in `failed` status with **`409 Conflict`**.
- Resets status to `pending`, sets `next_attempt_at = now`, clears last error/status/`delivered_at`, and **preserves `attempt_count` and past attempt rows**.
- Commits first, dispatches to Taskiq outside the transaction, and returns **`202 Accepted`** (if dispatch fails, the 2-minute sweeper picks it up).

### Every-5-Minute SLA Breach Check (`check_sla_breaches`)
- Runs on cron `*/5 * * * *` (`schedule_id: "check-sla-breaches-every-five-minutes"`).
- Queries overdue tickets using **partial PostgreSQL indexes** that ignore resolved, closed, and soft-deleted tickets:
  - `ix_tickets_first_response_due` (`first_response_at IS NULL AND status NOT IN ('resolved', 'closed') AND deleted_at IS NULL`)
  - `ix_tickets_resolution_due` (`status NOT IN ('resolved', 'closed') AND deleted_at IS NULL`)
- Checks `first_response` and `resolution` deadlines independently.
- Inserts into `sla_breaches` with **`ON CONFLICT ON CONSTRAINT uq_sla_breach_ticket_type DO NOTHING`** — guaranteeing each breach is recorded **once**, even if two runs overlap.
- Only for newly inserted breaches: writes a `ticket.sla_breached` audit event and matching `webhook_deliveries` outbox rows, commits, and dispatches after commit.

### GIN Full-Text Search
PulseDesk searches ticket titles, descriptions, **and** comments natively in PostgreSQL without an external search engine:
- `tickets.search_vector`: persisted computed `TSVECTOR` weighting **title as `A`** and **description as `B`**, indexed with **`GIN`** (`ix_tickets_search_vector`).
- `ticket_comments.search_vector`: persisted computed `TSVECTOR` on `body`, indexed with **`GIN`** (`ix_ticket_comments_search_vector`).
- `GET /api/v1/organizations/{org_id}/tickets?q=...` queries both tables with `websearch_to_tsquery('english', q)`, strictly scoped to the caller's organization (and customer visibility).

### Data Model & Composite Foreign Keys (14 Tables)
Tables: `users`, `refresh_tokens`, `organizations`, `organization_members`, `sla_policies`, `tickets`, `ticket_comments`, `tags`, `ticket_tags`, `ticket_events`, `sla_breaches`, `webhook_endpoints`, `webhook_deliveries`, and `webhook_delivery_attempts`.

Tenant isolation is enforced in PostgreSQL via **8 composite foreign keys**:
- `tickets(organization_id, assigned_to)` → `organization_members(organization_id, user_id)`
- `ticket_comments(organization_id, ticket_id)` → `tickets(organization_id, id)`
- `ticket_events(organization_id, ticket_id)` → `tickets(organization_id, id)`
- `sla_breaches(organization_id, ticket_id)` → `tickets(organization_id, id)`
- `ticket_tags(organization_id, ticket_id)` → `tickets(organization_id, id)`
- `ticket_tags(organization_id, tag_id)` → `tags(organization_id, id)`
- `webhook_deliveries(organization_id, webhook_endpoint_id)` → `webhook_endpoints(organization_id, id)`
- `webhook_deliveries(organization_id, ticket_event_id)` → `ticket_events(organization_id, id)`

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
│   ├── core/                   # authorization, security, rate_limiter, exceptions, logging, middleware
│   ├── db/
│   │   ├── base.py, session.py, connection.py
│   │   └── models/             # 14 SQLAlchemy ORM models
│   ├── schemas/                # Pydantic request/response schemas
│   ├── repositories/           # Data-access layer (org-scoped SQLAlchemy queries)
│   ├── services/               # Business logic, cache service, JobDispatcher protocol
│   ├── static/index.html       # Live landing page, status dashboard & flowchart
│   └── workers/                # broker.py, dispatcher.py, scheduler.py, tasks.py
├── .github/workflows/ci.yml    # 4-job GitHub Actions CI pipeline
├── migrations/                 # Async Alembic environment + versioned migrations
├── scripts/
│   └── clear_data.py           # Safe interactive DB/cache cleanup utility
├── tests/
│   ├── conftest.py             # Real pulsedesk_test DB bootstrap + Redis fixtures
│   ├── api/, core/, repositories/, schemas/, services/, workers/
│   ├── integration/            # Real PostgreSQL, Redis & Redis Streams broker tests
│   └── e2e_test.py             # Standalone 11-stage live HTTP E2E suite
├── Dockerfile                  # Multi-stage non-root production image (UID 10001)
├── docker-compose.yml          # Local PostgreSQL 18.6 + Redis 7 + app stack
├── .env.example                # Environment variable template
├── pyproject.toml
└── uv.lock
```

---

## Testing

PulseDesk has **3 testing layers** (**761 automated pytest tests** total: `751` outside `tests/integration/`, `8` PostgreSQL/Redis integration tests, `2` `broker_integration` tests — plus **11 E2E stages / 23 checks**):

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
- Uses a unique `run_id` per run so every user email, org slug, search token, tag name, and `X-Request-ID` is isolated.
- Displays **numbered stage banners** (`[Stage 1/11]` … `[Stage 11/11]`), live `[PASS]` / `[FAIL]` lines with timings and details, and a final summary table.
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
| 9/11 Multi-Tenancy & Composite FKs | All 23 cross-tenant read/write endpoints return `404`, 5 ID mix-ups return `404`, customer visibility & HTTP cache scope isolation, cross-tenant FTS isolation, 7/7 PostgreSQL composite FK violation checks |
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

## Deployment & CI/CD

### Live Production Deployment
- **API & Landing Page:** Deployed on **Render** at [https://pulsedesk-api-1xqa.onrender.com](https://pulsedesk-api-1xqa.onrender.com) (Swagger UI at `/docs`, ReDoc at `/redoc`, readiness probe at `/health/ready`).
- **Database:** **Neon PostgreSQL** with pooled `DATABASE_URL` for runtime traffic, direct `DATABASE_URL_UNPOOLED` for Alembic migrations, and automatic verified TLS (`ssl=True`) via `app/db/connection.py`.
- **Redis:** **Shared Upstash Redis** instance shared by the cache/rate-limit client and Taskiq `RedisStreamBroker` using separate connections and stream keys.
- **Container:** Multi-stage non-root `Dockerfile` built on `python:3.13-slim` with pinned `uv` (`0.14.0`), `uv sync --frozen --no-dev`, and runtime user UID `10001`.

### GitHub Actions CI (`.github/workflows/ci.yml`)
Every push to `main` and pull request runs 4 jobs:
1. **Code quality** — `uv lock --check`, `ruff check .`, `ruff format --check .`, `mypy app`.
2. **Automated tests (PostgreSQL 18 + Redis 7)** — `pytest -m "not broker_integration"` (759 tests) followed by `TASKIQ_BROKER=redis pytest -m broker_integration` (2 tests).
3. **End-to-end tests** — applies migrations, boots `uvicorn`, waits on `/health/ready`, and runs the 11-stage / 23-check `tests/e2e_test.py` suite.
4. **Build production Docker image** — verifies `docker build --tag pulsedesk:ci .`.

---

## Current Status & Next Steps

- **Completed:** Core API (29 routes across 7 modules), multi-tenant schema (14 tables, 8 composite FKs) & migrations, Redis caching/rate limiting, Taskiq worker/scheduler tasks, structured JSON logging, Sentry wiring, dynamic `/health/ready` topology detection, Neon TLS & Render deployment, multi-stage non-root `Dockerfile`, Docker Compose stack, 4-job GitHub Actions CI, 761 automated pytest tests, 11-stage / 23-check E2E suite, DB cleanup script, landing page, and updated demo video.
- **Optional next steps:** Custom `httpx` DNS-pinning transport hardening, load-test benchmarks, and automated database backup/restore drills.
