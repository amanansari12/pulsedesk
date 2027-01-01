"""
Main FastAPI application entry point.

Responsible for creating the application and managing
startup and shutdown operations.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from app.api.exception_handlers import register_exception_handlers
from app.api.v1.router import api_router
from app.config import settings
from app.workers.broker import broker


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

register_exception_handlers(app)
app.include_router(api_router)


@app.get("/health")
async def health_check():
    return {
        "status": "ok",
        "environment": settings.environment,
    }
