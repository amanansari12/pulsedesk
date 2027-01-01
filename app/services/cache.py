"""
Redis caching utilities.

Provides:
- JSON serialization and deserialization.
- Deterministic cache-key generation.
- Organization-level cache versioning.
- Tenant and customer visibility isolation.
- Graceful handling of Redis failures.

Redis is an optimization only. Cache failures must never
interrupt the primary application operation.
"""

import hashlib
import json
import logging
from typing import Any
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

DEFAULT_CACHE_TTL = 45

CACHE_PREFIX = "pulsedesk:cache"


class CacheService:
    """Handle Redis caching operations for PulseDesk."""

    def __init__(
        self,
        redis_client: Redis,
        ttl: int = DEFAULT_CACHE_TTL,
    ) -> None:
        """
        Initialize the cache service.

        Args:
            redis_client: Shared asynchronous Redis client.
            ttl: Default cache expiration time in seconds.
        """

        if ttl <= 0:
            raise ValueError("Cache TTL must be greater than zero.")

        self.redis = redis_client
        self.ttl = ttl

    async def get_json(self, key: str) -> Any | None:
        """
        Retrieve and deserialize a cached JSON value.

        Returns:
            The deserialized value when the key exists and
            contains valid JSON.

            None when the key is missing, invalid, or Redis
            is unavailable.
        """

        try:
            cached_value = await self.redis.get(key)

            if cached_value is None:
                return None

            return json.loads(cached_value)

        except (RedisError, OSError, ValueError, TypeError):
            logger.exception(
                "Failed to retrieve cache entry: %s",
                key,
            )
            return None

    async def set_json(
        self,
        key: str,
        value: Any,
        ttl: int | None = None,
    ) -> bool:
        """
        Serialize and store a value in Redis.

        Args:
            key: Redis cache key.
            value: JSON-serializable value.
            ttl: Optional expiration time in seconds.

        Returns:
            True when the cache write succeeds, otherwise False.
        """

        expiration = self.ttl if ttl is None else ttl

        if expiration <= 0:
            raise ValueError("Cache TTL must be greater than zero.")

        try:
            serialized_value = json.dumps(value)

            await self.redis.set(
                key,
                serialized_value,
                ex=expiration,
            )

            return True

        except (RedisError, OSError, TypeError, ValueError):
            logger.exception(
                "Failed to store cache entry: %s",
                key,
            )
            return False

    @staticmethod
    def organization_version_key(
        organization_id: UUID,
    ) -> str:
        """
        Generate the Redis key for an organization's cache version.

        Each organization has an independent version counter.
        """

        return f"{CACHE_PREFIX}:org:{organization_id}:version"

    async def get_organization_version(
        self,
        organization_id: UUID,
    ) -> int | None:
        """
        Retrieve the current cache version for an organization.

        Returns:
            The stored version, or zero when no version exists.

            None when Redis is unavailable or the stored version
            cannot be interpreted as a non-negative integer.

        Returning None on failure is important. It tells callers
        to bypass caching instead of accidentally using version zero.
        """

        key = self.organization_version_key(organization_id)

        try:
            version = await self.redis.get(key)

            if version is None:
                return 0

            parsed_version = int(version)

            if parsed_version < 0:
                logger.error(
                    "Invalid negative cache version for organization %s",
                    organization_id,
                )
                return None

            return parsed_version

        except (RedisError, OSError, ValueError, TypeError):
            logger.exception(
                "Failed to retrieve cache version for organization %s",
                organization_id,
            )
            return None

    async def invalidate_organization(
        self,
        organization_id: UUID,
    ) -> bool:
        """
        Invalidate organization cache entries by incrementing
        the organization's cache version.

        Existing cache entries become unreachable because future
        requests generate keys using the incremented version.

        Old entries expire naturally through their TTL.

        Returns:
            True when the version increment succeeds.
            False when Redis is unavailable.
        """

        key = self.organization_version_key(organization_id)

        try:
            await self.redis.incr(key)
            return True

        except (RedisError, OSError):
            logger.exception(
                "Failed to invalidate cache for organization %s",
                organization_id,
            )
            return False

    async def build_ticket_list_key(
        self,
        organization_id: UUID,
        *,
        scope: str,
        query_params: dict[str, Any],
    ) -> str | None:
        """
        Build a deterministic cache key for a ticket-list request.

        The key includes:
        - Organization ID.
        - Organization cache version.
        - Visibility scope.
        - Normalized query parameters.

        Customer visibility scopes must contain the customer ID.
        For example:
            all
            user:11111111-1111-1111-1111-111111111111

        Returns:
            A cache key when the organization version is available.

            None when Redis cannot provide the organization version.
            Callers must bypass caching when None is returned.
        """

        if not scope:
            raise ValueError("Cache visibility scope cannot be empty.")

        version = await self.get_organization_version(
            organization_id,
        )

        # Never generate a version-zero key when Redis is unavailable.
        if version is None:
            return None

        normalized_query = json.dumps(
            query_params,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )

        query_hash = hashlib.sha256(
            normalized_query.encode("utf-8"),
        ).hexdigest()

        return (
            f"{CACHE_PREFIX}:org:{organization_id}:"
            f"v{version}:tickets:{scope}:{query_hash}"
        )
