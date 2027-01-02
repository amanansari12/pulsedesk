"""
Database engine and session management for PulseDesk.
"""

from collections.abc import AsyncGenerator
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.db.connection import prepare_asyncpg_connection


def _build_engine():
    """Build the asynchronous SQLAlchemy engine."""

    database_url, connect_args = prepare_asyncpg_connection(settings.database_url)

    # Neon pooled endpoints use PgBouncer transaction pooling.
    if "-pooler." in database_url:
        connect_args["prepared_statement_name_func"] = lambda: f"__asyncpg_{uuid4()}__"

        return create_async_engine(
            database_url,
            echo=False,
            poolclass=NullPool,
            connect_args=connect_args,
        )

    return create_async_engine(
        database_url,
        echo=False,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


engine = _build_engine()

async_session_factory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db_session() -> AsyncGenerator[AsyncSession]:
    """Provide an asynchronous database session for a request."""

    async with async_session_factory() as session:
        yield session
