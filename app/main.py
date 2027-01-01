"""
Main FastAPI application entry point.

Responsible for creating the application and managing
startup and shutdown operations.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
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

    # Store the client so API dependencies can access it.
    app.state.redis = redis_client

    try:
        # Verify that Redis is reachable.
        await redis_client.ping()

        # Initialize the Taskiq broker.
        await broker.startup()

        yield

    finally:
        # Close the Taskiq broker connection.
        await broker.shutdown()

        # Close the application Redis connection.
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


@app.get("/health/ready")
async def readiness_check(request: Request):
    """
    Check whether the application is ready to handle requests.

    Verifies that PostgreSQL and Redis are reachable.
    """

    try:
        # Check PostgreSQL connectivity.
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

        # Check Redis connectivity.
        redis_client = request.app.state.redis
        await redis_client.ping()

    except (SQLAlchemyError, RedisError, OSError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Service is not ready.",
        )

    return {
        "status": "ok",
        "environment": settings.environment,
        "dependencies": {
            "database": "ok",
            "redis": "ok",
        },
    }
