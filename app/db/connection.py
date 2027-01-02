"""PostgreSQL connection helpers for SQLAlchemy asyncpg."""

from typing import Any

from sqlalchemy.engine import make_url


def prepare_asyncpg_connection(
    database_url: str,
) -> tuple[str, dict[str, Any]]:
    """Normalize PostgreSQL URL parameters for the asyncpg driver."""

    url = make_url(database_url)
    query = dict(url.query)

    # Extract and remove libpq-specific connection parameters.
    query.pop("sslmode", None)
    query.pop("channel_binding", None)

    connect_args: dict[str, Any] = {}

    hostname = url.host or ""

    if hostname.endswith(".neon.tech"):
        # Use Python's default SSL context.
        # asyncpg enables full certificate and hostname verification.
        connect_args["ssl"] = True

    normalized_url = url.set(query=query).render_as_string(hide_password=False)

    return normalized_url, connect_args
