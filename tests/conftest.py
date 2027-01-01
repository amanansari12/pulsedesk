"""Shared pytest fixtures for unit and real-service integration tests."""

import os
import subprocess
import sys
from collections.abc import AsyncGenerator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

# Must run before any app module is imported so broker.py picks InMemoryBroker
# for normal test runs, while allowing TASKIQ_BROKER=redis for broker tests.
os.environ.setdefault("TASKIQ_BROKER", "memory")

import asyncpg
import pytest
import pytest_asyncio
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.config import settings

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_TABLES_TO_TRUNCATE = (
    "webhook_delivery_attempts",
    "webhook_deliveries",
    "webhook_endpoints",
    "sla_breaches",
    "ticket_events",
    "ticket_tags",
    "ticket_comments",
    "tickets",
    "tags",
    "sla_policies",
    "refresh_tokens",
    "organization_members",
    "organizations",
    "users",
)


def _derive_test_database_url() -> str:
    """Return the PostgreSQL URL for the isolated test database."""
    explicit_url = os.environ.get("TEST_DATABASE_URL")
    if explicit_url:
        return explicit_url

    parsed = urlsplit(settings.database_url)
    db_name = parsed.path.lstrip("/")
    test_db_name = db_name if db_name.endswith("_test") else f"{db_name}_test"
    return urlunsplit(
        (parsed.scheme, parsed.netloc, f"/{test_db_name}", parsed.query, "")
    )


def _to_asyncpg_url(sqlalchemy_url: str) -> str:
    """Convert a SQLAlchemy asyncpg URL into a plain asyncpg DSN."""
    return sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def _ensure_test_database_exists(test_db_url: str) -> None:
    """Create the test database if it does not already exist."""
    parsed = urlsplit(_to_asyncpg_url(test_db_url))
    target_db = parsed.path.lstrip("/")
    if not target_db or not target_db.replace("_", "").isalnum():
        raise ValueError(f"Unsafe test database name: {target_db!r}")

    admin_dsn = urlunsplit(
        (parsed.scheme, parsed.netloc, "/postgres", parsed.query, "")
    )
    conn = await asyncpg.connect(admin_dsn)
    try:
        exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1",
            target_db,
        )
        if not exists:
            await conn.execute(f'CREATE DATABASE "{target_db}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """Database URL isolated from the development database."""
    return _derive_test_database_url()


@pytest.fixture(scope="session")
def migrated_test_database(test_database_url: str) -> str:
    """Ensure the test database exists and is migrated to Alembic head."""
    import asyncio

    asyncio.run(_ensure_test_database_exists(test_database_url))

    migration_env = os.environ.copy()
    migration_env["DATABASE_URL"] = test_database_url

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        env=migration_env,
        check=True,
    )

    return test_database_url


@pytest_asyncio.fixture
async def pg_engine(
    migrated_test_database: str,
) -> AsyncGenerator[AsyncEngine]:
    """Provide a NullPool async engine bound to the current test event loop."""
    engine = create_async_engine(
        migrated_test_database,
        poolclass=NullPool,
        echo=False,
    )
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def pg_session_factory(
    pg_engine: AsyncEngine,
) -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    """Provide a session factory and truncate all tables after each test."""
    factory = async_sessionmaker(
        bind=pg_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    try:
        yield factory
    finally:
        async with pg_engine.begin() as conn:
            table_list = ", ".join(_TABLES_TO_TRUNCATE)
            await conn.execute(
                text(f"TRUNCATE TABLE {table_list} RESTART IDENTITY CASCADE")
            )


@pytest_asyncio.fixture
async def pg_session(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession]:
    """Provide an isolated AsyncSession against real PostgreSQL."""
    async with pg_session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def redis_cache_client() -> AsyncGenerator[Redis]:
    """Provide a real async Redis client pointed at REDIS_CACHE_URL."""
    client = Redis.from_url(settings.redis_cache_url, decode_responses=True)
    await client.ping()
    try:
        yield client
    finally:
        await client.aclose()
