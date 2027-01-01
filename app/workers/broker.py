"""Taskiq broker configuration for PulseDesk.

This module is responsible for creating and configuring the Taskiq broker
used by PulseDesk to dispatch background jobs.

It supports two broker implementations:

1. InMemoryBroker: Used for local development and testing.
2. RedisStreamBroker: Used for persistent background job processing
   through Redis Streams.

When Redis is used, SmartRetryMiddleware is registered to automatically
retry failed tasks with configurable delays and jitter.
"""

import sentry_sdk

# Base broker interface and in-memory broker implementation from Taskiq.
from taskiq import AsyncBroker, InMemoryBroker, TaskiqEvents, TaskiqState

# Middleware that provides automatic retry functionality for failed tasks.
from taskiq.middlewares import SmartRetryMiddleware

# Redis Streams-based broker implementation for distributed task processing.
from taskiq_redis import RedisStreamBroker

# Application settings containing the broker selection and Redis URL.
from app.config import settings


def build_broker() -> AsyncBroker:
    """Create and return the configured Taskiq broker.

    The broker implementation is selected using the TASKIQ_BROKER setting.

    Broker selection:
        - "memory": Creates an InMemoryBroker.
        - "redis": Creates a RedisStreamBroker connected to the configured
          Redis broker URL.

    For the Redis broker, SmartRetryMiddleware is registered to handle
    failed task executions automatically.

    Retry configuration:
        - default_retry_count: Maximum number of retry attempts.
        - default_delay: Initial retry delay in seconds.
        - use_jitter: Adds randomness to retry delays to prevent multiple
          tasks from retrying simultaneously.
        - use_delay_exponent: Enables exponential backoff between retries.
        - max_delay_exponent: Maximum exponent used when calculating
          exponential retry delays.

    Returns:
        AsyncBroker: The configured Taskiq broker instance.

    Raises:
        ValueError: If the configured broker type is neither "memory"
            nor "redis".
    """

    # Use the in-memory broker when the application is configured for
    # local development or testing.
    # Tasks are stored in memory and are not persisted across restarts.
    if settings.taskiq_broker == "memory":
        return InMemoryBroker()

    # Only the "memory" and "redis" broker implementations are supported.
    # Raise an error immediately if an unsupported broker is configured.
    if settings.taskiq_broker != "redis":
        raise ValueError(f"Unsupported Taskiq broker: {settings.taskiq_broker}")

    # Create a Redis Streams broker using the configured Redis connection URL.
    # Register SmartRetryMiddleware to automatically retry failed tasks.
    return RedisStreamBroker(url=settings.redis_broker_url).with_middlewares(
        SmartRetryMiddleware(
            # Allow up to 3 retry attempts when a task execution fails.
            default_retry_count=3,
            # Set the initial retry delay to 5 seconds.
            default_delay=5,
            # Add random variation to retry delays.
            # This helps distribute retries and prevents retry spikes.
            use_jitter=True,
            # Enable exponential backoff.
            # The delay increases exponentially between retry attempts.
            use_delay_exponent=True,
            # Limit the exponential delay factor to 60.
            max_delay_exponent=60,
        )
    )


# Create the shared broker instance used by workers and the application.
broker = build_broker()


def _init_sentry() -> None:
    """Initialize Sentry for worker and scheduler processes when configured."""
    if (
        settings.sentry_dsn is not None
        and settings.sentry_dsn.get_secret_value().strip()
    ):
        sentry_sdk.init(
            dsn=settings.sentry_dsn.get_secret_value().strip(),
            environment=settings.environment,
            send_default_pii=False,
        )


@broker.on_event(TaskiqEvents.WORKER_STARTUP)
async def _on_worker_startup(state: TaskiqState) -> None:
    """Configure Sentry when a Taskiq worker process starts."""
    _init_sentry()


@broker.on_event(TaskiqEvents.CLIENT_STARTUP)
async def _on_client_startup(state: TaskiqState) -> None:
    """Configure Sentry when a Taskiq client or scheduler starts."""
    _init_sentry()
