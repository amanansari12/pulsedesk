"""Background job dispatching interface for application services."""

from typing import Protocol
from uuid import UUID


class JobDispatcher(Protocol):
    """Define the interface for dispatching background jobs."""

    async def enqueue_webhook_delivery(self, delivery_id: UUID) -> None:
        """Enqueue a webhook delivery for background processing."""
        ...
