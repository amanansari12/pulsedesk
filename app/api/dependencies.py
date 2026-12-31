"""
Shared dependencies used by API endpoints.
"""

from fastapi import Request
from redis.asyncio import Redis


def get_redis_client(request: Request) -> Redis:
    """
    Retrieve the application-wide Redis client.

    Args:
        request: Current FastAPI request.

    Returns:
        Redis: Shared asynchronous Redis client.
    """

    return request.app.state.redis
