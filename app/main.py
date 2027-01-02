"""
Main FastAPI application entry point.

Responsible for creating the application and managing
startup and shutdown operations.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

import sentry_sdk
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.exception_handlers import register_exception_handlers
from app.api.v1.router import api_router
from app.config import settings
from app.core.logging import configure_logging
from app.core.middleware import RequestLoggingMiddleware
from app.db.session import engine
from app.workers.broker import broker

configure_logging()

if settings.sentry_dsn is not None and settings.sentry_dsn.get_secret_value().strip():
    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value().strip(),
        environment=settings.environment,
        send_default_pii=False,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """
    Manage application startup and shutdown.

    Startup:
        Initialize Redis and the Taskiq broker.

    Shutdown:
        Close Redis and the Taskiq broker connections.
    """

    # Create the Redis client for caching and rate limiting.
    redis_client = Redis.from_url(
        settings.redis_cache_url,
        decode_responses=True,  # Redis responses containing strings are returned as Python strings instead of bytes.
    )

    # Create a separate Redis client for broker readiness checks.
    broker_redis_client = Redis.from_url(
        settings.redis_broker_url,
        decode_responses=True,
    )

    # Store the clients so API dependencies and readiness checks can access them.
    app.state.redis = redis_client
    app.state.broker_redis = broker_redis_client

    try:
        # Verify that cache Redis is reachable.
        await redis_client.ping()

        # Initialize the Taskiq broker.
        await broker.startup()

        yield

    finally:
        # Close the Taskiq broker connection.
        await broker.shutdown()

        # Close the Redis connections.
        await broker_redis_client.aclose()
        await redis_client.aclose()


app = FastAPI(
    title=settings.app_name,
    description="Production-style multi-tenant customer support backend.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allowed_origins,
    allow_credentials=False,
    allow_methods=[
        "GET",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "OPTIONS",
    ],
    allow_headers=[
        "Authorization",
        "Content-Type",
    ],
)
app.add_middleware(RequestLoggingMiddleware)

register_exception_handlers(app)
app.include_router(api_router)

LANDING_PAGE_PATH = Path(__file__).resolve().parent / "static" / "index.html"


@app.get("/", include_in_schema=False)
async def landing_page() -> FileResponse:
    """Serve the single-page PulseDesk status and API entry point."""
    return FileResponse(LANDING_PAGE_PATH, media_type="text/html")


@app.get("/health/live")
@app.get("/health", include_in_schema=False)
async def health_check():
    """
    Check whether the application process is running.

    This endpoint does not check external dependencies.
    """

    return {
        "status": "ok",
        "environment": settings.environment,
    }


def _redis_target(url: str) -> tuple[str, str | None, int | None, str]:
    """Extract normalized non-secret identity fields for a Redis URL."""
    parsed = urlparse(url.strip())
    db = parsed.path.lstrip("/") or "0"
    return (parsed.scheme, parsed.hostname, parsed.port, db)


def _describe_redis_topology() -> tuple[bool, str, str]:
    """Describe cache and broker Redis roles from ENV without exposing secrets."""
    cache = _redis_target(settings.redis_cache_url)
    broker = _redis_target(settings.redis_broker_url)

    if cache == broker:
        return (
            True,
            "Shared Redis · Cache & limits",
            "Shared Redis · Taskiq streams",
        )

    if cache[:3] == broker[:3]:
        return (
            False,
            f"DB {cache[3]} · Cache & limits",
            f"DB {broker[3]} · Taskiq streams",
        )

    return (
        False,
        "Dedicated Redis · Cache & limits",
        "Dedicated Redis · Taskiq streams",
    )


@app.get("/health/ready")
async def readiness_check(request: Request):
    """
    Check whether the application is ready to handle requests.

    Verifies that PostgreSQL, cache Redis, and broker Redis are reachable.
    """

    try:
        # Check PostgreSQL connectivity.
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

        # Check cache/rate-limit Redis connectivity.
        redis_client = request.app.state.redis
        await redis_client.ping()

        # Check Taskiq broker Redis connectivity.
        broker_redis_client = request.app.state.broker_redis
        await broker_redis_client.ping()

    except (SQLAlchemyError, RedisError, OSError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service is not ready.",
        )

    redis_shared, redis_cache_role, redis_broker_role = _describe_redis_topology()

    return {
        "status": "ok",
        "environment": settings.environment,
        "version": app.version,
        "dependencies": {
            "database": "ok",
            "redis": "ok",
            "redis_broker": "ok",
        },
        "redis_shared": redis_shared,
        "redis_cache_role": redis_cache_role,
        "redis_broker_role": redis_broker_role,
    }
