"""Unit tests for the Redis-backed rate limiter."""

from unittest.mock import AsyncMock

import pytest
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.rate_limiter import RateLimiter

# ---------------------------------------------------------
# Fixtures
# ---------------------------------------------------------


@pytest.fixture
def redis_mock() -> AsyncMock:
    """Provide a mocked asynchronous Redis client."""

    mock = AsyncMock(spec=Redis)

    # Explicitly make eval an AsyncMock because Redis.eval
    # must be awaited by the RateLimiter.
    mock.eval = AsyncMock()

    return mock


@pytest.fixture
def rate_limiter(redis_mock: AsyncMock) -> RateLimiter:
    """Provide a RateLimiter using mocked Redis."""

    return RateLimiter(redis_mock)


# ---------------------------------------------------------
# Successful rate-limit checks
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_check_allows_request_within_limit(
    redis_mock: AsyncMock,
    rate_limiter: RateLimiter,
) -> None:
    """Verify that requests within the limit are allowed."""

    redis_mock.eval.return_value = [3, 1]

    decision = await rate_limiter.check(
        key="rate_limit:user:123",
        limit=5,
        window_seconds=1,
    )

    assert decision.allowed is True
    assert decision.limit == 5
    assert decision.remaining == 2
    assert decision.retry_after == 0

    redis_mock.eval.assert_awaited_once()


@pytest.mark.asyncio
async def test_check_rejects_request_exceeding_limit(
    redis_mock: AsyncMock,
    rate_limiter: RateLimiter,
) -> None:
    """Verify that requests exceeding the limit are rejected."""

    redis_mock.eval.return_value = [6, 1]

    decision = await rate_limiter.check(
        key="rate_limit:user:123",
        limit=5,
        window_seconds=1,
    )

    assert decision.allowed is False
    assert decision.limit == 5
    assert decision.remaining == 0
    assert decision.retry_after == 1

    redis_mock.eval.assert_awaited_once()


# ---------------------------------------------------------
# Input validation
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_check_rejects_non_positive_limit(
    redis_mock: AsyncMock,
    rate_limiter: RateLimiter,
) -> None:
    """Verify that a non-positive request limit raises ValueError."""

    with pytest.raises(
        ValueError,
        match="Rate limit must be greater than zero",
    ):
        await rate_limiter.check(
            key="rate_limit:user:123",
            limit=0,
            window_seconds=1,
        )

    redis_mock.eval.assert_not_awaited()


@pytest.mark.asyncio
async def test_check_rejects_non_positive_window(
    redis_mock: AsyncMock,
    rate_limiter: RateLimiter,
) -> None:
    """Verify that a non-positive window raises ValueError."""

    with pytest.raises(
        ValueError,
        match="Window duration must be greater than zero",
    ):
        await rate_limiter.check(
            key="rate_limit:user:123",
            limit=5,
            window_seconds=0,
        )

    redis_mock.eval.assert_not_awaited()


# ---------------------------------------------------------
# Redis failure handling
# ---------------------------------------------------------


@pytest.mark.asyncio
async def test_check_propagates_redis_error(
    redis_mock: AsyncMock,
    rate_limiter: RateLimiter,
) -> None:
    """Verify that Redis errors propagate to the calling dependency."""

    redis_mock.eval.side_effect = RedisError(
        "Redis connection failed",
    )

    with pytest.raises(
        RedisError,
        match="Redis connection failed",
    ):
        await rate_limiter.check(
            key="rate_limit:user:123",
            limit=5,
            window_seconds=1,
        )

    redis_mock.eval.assert_awaited_once()
