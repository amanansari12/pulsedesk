"""
Database engine and session management for PulseDesk.

The application uses the pooled PostgreSQL URL when connecting to Neon.
Local development and CI can use regular SQLAlchemy connection pooling.
"""

from collections.abc import AsyncGenerator
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings


def _build_engine():
    """
    Build the asynchronous SQLAlchemy engine.

    Neon pooled endpoints use PgBouncer transaction pooling.
    NullPool prevents SQLAlchemy from retaining client connections,
    while unique prepared statement names avoid collisions.

    Non-pooled connections use SQLAlchemy's normal connection pool.
    """

    database_url = settings.database_url

    if "-pooler." in database_url:
        return create_async_engine(
            database_url,
            echo=False,
            poolclass=NullPool,
            connect_args={
                "prepared_statement_name_func": (lambda: f"__asyncpg_{uuid4()}__"),
            },
        )

    return create_async_engine(
        database_url,
        echo=False,
        pool_pre_ping=True,
    )


# Create the database engine once per application process.
engine = _build_engine()

# Factory for generating asynchronous database sessions.
async_session_factory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db_session() -> AsyncGenerator[AsyncSession]:
    """
    Provide an asynchronous database session for a FastAPI request.

    Each request receives its own session, which is closed automatically
    when the request finishes.
    """
    async with async_session_factory() as session:
        yield session
