from dataclasses import dataclass

from redis.asyncio import Redis

# Redis executes this entire script atomically.
# No other Redis command can interleave between these operations.
RATE_LIMIT_SCRIPT = """
local current = redis.call('INCR', KEYS[1])

if current == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end

local ttl = redis.call('TTL', KEYS[1])

return {current, ttl}
"""


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Result of a rate-limit check."""

    allowed: bool
    limit: int
    remaining: int
    retry_after: int


class RateLimiter:
    """Redis-backed fixed-window rate limiter."""

    def __init__(self, redis_client: Redis) -> None:
        self.redis = redis_client

    async def check(
        self,
        key: str,
        limit: int,
        window_seconds: int,
    ) -> RateLimitDecision:
        """
        Check whether a request is within its rate limit.

        Args:
            key: Unique Redis key identifying the rate-limit bucket.
            limit: Maximum requests allowed in the window.
            window_seconds: Duration of the rate-limit window.

        Returns:
            RateLimitDecision containing the result of the check.

        Raises:
            ValueError: If limit or window_seconds is not positive.
            RedisError: If Redis operations fail.
        """

        if limit <= 0:
            raise ValueError("Rate limit must be greater than zero.")

        if window_seconds <= 0:
            raise ValueError("Window duration must be greater than zero.")

        result = await self.redis.eval(
            RATE_LIMIT_SCRIPT,
            1,
            key,
            window_seconds,
        )

        current_count = int(result[0])
        ttl = int(result[1])

        allowed = current_count <= limit

        return RateLimitDecision(
            allowed=allowed,
            limit=limit,
            remaining=max(0, limit - current_count),
            retry_after=max(1, ttl) if not allowed else 0,
        )
