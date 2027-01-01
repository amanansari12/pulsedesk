"""Safely erase all application data from the PostgreSQL database.

Truncates all PulseDesk data tables while keeping the schema and
`alembic_version` intact. Optionally deletes cache and rate-limit keys
in Redis (without ever running FLUSHALL).

Usage:
    uv run python scripts/clear_data.py
    uv run python scripts/clear_data.py --dry-run
    uv run python scripts/clear_data.py --yes --clear-redis-cache
"""

import argparse
import asyncio
import sys
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg  # type: ignore[import-untyped]
from redis.asyncio import Redis

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import settings

# All application data tables (alembic_version is intentionally excluded).
DATA_TABLES = (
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


def _to_asyncpg_dsn(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def _get_row_counts(conn: asyncpg.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in DATA_TABLES:
        counts[table] = int(await conn.fetchval(f'SELECT count(*) FROM "{table}"'))
    return counts


async def _clear_redis_cache_keys(cache_url: str, dry_run: bool) -> int:
    redis_client = Redis.from_url(cache_url, decode_responses=True)
    try:
        await redis_client.ping()
        keys: list[str] = []
        for pattern in ("pulsedesk:cache:*", "rate_limit:*"):
            async for key in redis_client.scan_iter(match=pattern):
                keys.append(key)

        if not dry_run and keys:
            await redis_client.delete(*keys)
        return len(keys)
    finally:
        await redis_client.aclose()


async def clear_data(
    *,
    yes: bool,
    force: bool,
    dry_run: bool,
    clear_redis_cache: bool,
) -> int:
    parsed_db = urlsplit(_to_asyncpg_dsn(settings.database_url))
    db_target = f"{parsed_db.hostname}:{parsed_db.port}{parsed_db.path}"

    print("=" * 64)
    print("PulseDesk Database Cleanup")
    print(f"  Environment : {settings.environment}")
    print(f"  PostgreSQL  : {db_target}")
    print(f"  Clear cache : {clear_redis_cache} ({settings.redis_cache_url})")
    print(f"  Dry run     : {dry_run}")
    print("=" * 64)

    if settings.environment.lower() == "production" and not force and not dry_run:
        print(
            "ABORTED: Refusing to erase data when ENVIRONMENT=production. "
            "Pass --force if you are absolutely sure."
        )
        return 1

    conn = await asyncpg.connect(_to_asyncpg_dsn(settings.database_url))
    try:
        before_counts = await _get_row_counts(conn)
        total_rows = sum(before_counts.values())

        print("\nCurrent row counts:")
        for table, count in before_counts.items():
            print(f"  - {table:<26} {count}")
        print(f"Total rows: {total_rows}")

        if dry_run:
            if clear_redis_cache:
                key_count = await _clear_redis_cache_keys(
                    settings.redis_cache_url, dry_run=True
                )
                print(f"Redis cache/rate-limit keys that would be deleted: {key_count}")
            print("\nDry run complete — no data was deleted.")
            return 0

        if not yes:
            db_name = parsed_db.path.lstrip("/")
            confirm = input(
                f"\nType '{db_name}' to permanently erase all {total_rows} rows: "
            ).strip()
            if confirm != db_name:
                print("Cancelled — no data was deleted.")
                return 0

        table_list = ", ".join(f'"{table}"' for table in DATA_TABLES)
        async with conn.transaction():
            await conn.execute(
                f"TRUNCATE TABLE {table_list} RESTART IDENTITY CASCADE"
            )

        after_counts = await _get_row_counts(conn)
        remaining = sum(after_counts.values())
        print(f"\nPostgreSQL cleared. Remaining rows across data tables: {remaining}")

        if clear_redis_cache:
            deleted_keys = await _clear_redis_cache_keys(
                settings.redis_cache_url, dry_run=False
            )
            print(f"Redis cache/rate-limit keys deleted: {deleted_keys}")

        print("Done. Schema and alembic_version were preserved.")
        return 0
    finally:
        await conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Erase all application data from PulseDesk PostgreSQL DB."
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive confirmation prompt.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow running when ENVIRONMENT=production.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show current row counts without deleting anything.",
    )
    parser.add_argument(
        "--clear-redis-cache",
        action="store_true",
        help="Also delete pulsedesk:cache:* and rate_limit:* keys from REDIS_CACHE_URL.",
    )
    args = parser.parse_args()
    return asyncio.run(
        clear_data(
            yes=args.yes,
            force=args.force,
            dry_run=args.dry_run,
            clear_redis_cache=args.clear_redis_cache,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
