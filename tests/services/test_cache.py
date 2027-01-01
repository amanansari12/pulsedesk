"""Unit tests for the Redis CacheService."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from redis.exceptions import RedisError

from app.services.cache import DEFAULT_CACHE_TTL, CacheService

# ---------------------------------------------------------
# Fixtures
# ---------------------------------------------------------


@pytest.fixture
def redis_mock() -> AsyncMock:
    """Provide a mocked asynchronous Redis client."""
    return AsyncMock()


@pytest.fixture
def cache_service(redis_mock: AsyncMock) -> CacheService:
    """Provide a CacheService backed by mocked Redis."""
    return CacheService(redis_mock)


# ---------------------------------------------------------
# JSON retrieval
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_json_returns_deserialized_value(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that cached JSON is correctly deserialized."""

    redis_mock.get.return_value = '{"id": 1, "title": "Test"}'

    result = await cache_service.get_json("test:key")

    assert result == {"id": 1, "title": "Test"}

    redis_mock.get.assert_awaited_once_with("test:key")


@pytest.mark.asyncio
async def test_get_json_returns_none_when_key_missing(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that a missing cache entry returns None."""

    redis_mock.get.return_value = None

    result = await cache_service.get_json("test:key")

    assert result is None


@pytest.mark.asyncio
async def test_get_json_handles_redis_error(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that Redis errors do not interrupt the application."""

    redis_mock.get.side_effect = RedisError("Redis unavailable")

    result = await cache_service.get_json("test:key")

    assert result is None


@pytest.mark.asyncio
async def test_get_json_handles_invalid_json(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that malformed cached JSON is treated as a cache miss."""

    redis_mock.get.return_value = "{invalid json"

    result = await cache_service.get_json("test:key")

    assert result is None


# ---------------------------------------------------------
# JSON storage
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_set_json_stores_serialized_value(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that values are serialized and stored in Redis."""

    result = await cache_service.set_json(
        "test:key",
        {"id": 1},
    )

    assert result is True

    redis_mock.set.assert_awaited_once_with(
        "test:key",
        '{"id": 1}',
        ex=DEFAULT_CACHE_TTL,
    )


@pytest.mark.asyncio
async def test_set_json_uses_custom_ttl(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that a custom cache expiration time is respected."""

    result = await cache_service.set_json(
        "test:key",
        {"id": 1},
        ttl=60,
    )

    assert result is True

    redis_mock.set.assert_awaited_once_with(
        "test:key",
        '{"id": 1}',
        ex=60,
    )


@pytest.mark.asyncio
async def test_set_json_handles_redis_error(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that Redis write failures return False."""

    redis_mock.set.side_effect = RedisError("Redis unavailable")

    result = await cache_service.set_json(
        "test:key",
        {"id": 1},
    )

    assert result is False


@pytest.mark.asyncio
async def test_set_json_handles_non_serializable_value(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that non-serializable values do not break the application."""

    result = await cache_service.set_json(
        "test:key",
        {"invalid": object()},
    )

    assert result is False

    redis_mock.set.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_json_rejects_non_positive_ttl(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that a non-positive TTL is rejected."""

    with pytest.raises(ValueError):
        await cache_service.set_json(
            "test:key",
            {"id": 1},
            ttl=0,
        )

    redis_mock.set.assert_not_awaited()


# ---------------------------------------------------------
# Organization cache versioning
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_get_organization_version_returns_zero_when_missing(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that an organization without a version starts at zero."""

    organization_id = uuid4()
    redis_mock.get.return_value = None

    result = await cache_service.get_organization_version(
        organization_id,
    )

    assert result == 0

    redis_mock.get.assert_awaited_once_with(
        cache_service.organization_version_key(organization_id),
    )


@pytest.mark.asyncio
async def test_get_organization_version_returns_stored_version(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that an existing organization version is retrieved."""

    organization_id = uuid4()
    redis_mock.get.return_value = "5"

    result = await cache_service.get_organization_version(
        organization_id,
    )

    assert result == 5


@pytest.mark.asyncio
async def test_get_organization_version_handles_redis_error(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """
    Verify that Redis failure returns None instead of version zero.

    None tells callers to bypass caching.
    """

    organization_id = uuid4()

    redis_mock.get.side_effect = RedisError("Redis unavailable")

    result = await cache_service.get_organization_version(
        organization_id,
    )

    assert result is None


@pytest.mark.asyncio
async def test_get_organization_version_handles_invalid_version(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that an invalid stored version returns None."""

    redis_mock.get.return_value = "invalid"

    result = await cache_service.get_organization_version(
        uuid4(),
    )

    assert result is None


@pytest.mark.asyncio
async def test_get_organization_version_rejects_negative_version(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that negative cache versions are rejected."""

    redis_mock.get.return_value = "-1"

    result = await cache_service.get_organization_version(
        uuid4(),
    )

    assert result is None


@pytest.mark.asyncio
async def test_invalidate_organization_increments_version(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that invalidation increments the organization version."""

    organization_id = uuid4()

    result = await cache_service.invalidate_organization(
        organization_id,
    )

    assert result is True

    redis_mock.incr.assert_awaited_once_with(
        cache_service.organization_version_key(organization_id),
    )


@pytest.mark.asyncio
async def test_invalidate_organization_handles_redis_error(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that invalidation failures return False."""

    redis_mock.incr.side_effect = RedisError("Redis unavailable")

    result = await cache_service.invalidate_organization(uuid4())

    assert result is False


# ---------------------------------------------------------
# Ticket-list cache key generation
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_ticket_list_cache_key_is_deterministic(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that equivalent query parameters generate the same key."""

    organization_id = uuid4()
    redis_mock.get.return_value = "2"

    first_key = await cache_service.build_ticket_list_key(
        organization_id,
        scope="all",
        query_params={
            "status": "OPEN",
            "page": 1,
            "limit": 20,
        },
    )

    second_key = await cache_service.build_ticket_list_key(
        organization_id,
        scope="all",
        query_params={
            "limit": 20,
            "page": 1,
            "status": "OPEN",
        },
    )

    assert first_key is not None
    assert first_key == second_key


@pytest.mark.asyncio
async def test_ticket_list_cache_key_differs_by_organization(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that different organizations receive different cache keys."""

    redis_mock.get.return_value = "0"

    first_key = await cache_service.build_ticket_list_key(
        uuid4(),
        scope="all",
        query_params={"page": 1},
    )

    second_key = await cache_service.build_ticket_list_key(
        uuid4(),
        scope="all",
        query_params={"page": 1},
    )

    assert first_key != second_key


@pytest.mark.asyncio
async def test_ticket_list_cache_key_differs_by_customer_scope(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that different customers cannot share ticket-list entries."""

    organization_id = uuid4()
    redis_mock.get.return_value = "0"

    first_key = await cache_service.build_ticket_list_key(
        organization_id,
        scope="user:user-1",
        query_params={"page": 1},
    )

    second_key = await cache_service.build_ticket_list_key(
        organization_id,
        scope="user:user-2",
        query_params={"page": 1},
    )

    assert first_key != second_key


@pytest.mark.asyncio
async def test_ticket_list_cache_key_differs_by_query_parameters(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that different filters generate different cache keys."""

    organization_id = uuid4()
    redis_mock.get.return_value = "0"

    first_key = await cache_service.build_ticket_list_key(
        organization_id,
        scope="all",
        query_params={"status": "OPEN"},
    )

    second_key = await cache_service.build_ticket_list_key(
        organization_id,
        scope="all",
        query_params={"status": "CLOSED"},
    )

    assert first_key != second_key


@pytest.mark.asyncio
async def test_ticket_list_cache_key_changes_after_version_increment(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that changing the organization version changes its cache key."""

    organization_id = uuid4()
    redis_mock.get.side_effect = ["0", "1"]

    first_key = await cache_service.build_ticket_list_key(
        organization_id,
        scope="all",
        query_params={"page": 1},
    )

    second_key = await cache_service.build_ticket_list_key(
        organization_id,
        scope="all",
        query_params={"page": 1},
    )

    assert first_key != second_key


@pytest.mark.asyncio
async def test_ticket_list_cache_key_is_none_when_version_lookup_fails(
    cache_service: CacheService,
    redis_mock: AsyncMock,
) -> None:
    """Verify that cache-key generation is bypassed on Redis failure."""

    redis_mock.get.side_effect = RedisError("Redis unavailable")

    result = await cache_service.build_ticket_list_key(
        uuid4(),
        scope="all",
        query_params={"page": 1},
    )

    assert result is None


@pytest.mark.asyncio
async def test_ticket_list_cache_key_rejects_empty_scope(
    cache_service: CacheService,
) -> None:
    """Verify that an empty visibility scope is rejected."""

    with pytest.raises(ValueError):
        await cache_service.build_ticket_list_key(
            uuid4(),
            scope="",
            query_params={"page": 1},
        )
