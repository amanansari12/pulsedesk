"""Taskiq-backed implementation of the job dispatcher."""

from uuid import UUID


class TaskiqJobDispatcher:
    """Dispatch background jobs through the configured Taskiq broker."""

    async def enqueue_webhook_delivery(
        self,
        delivery_id: UUID,
    ) -> None:
        """Enqueue a webhook delivery using its database identifier.

        Args:
            delivery_id: UUID of the persisted webhook delivery.
        """
        # Import lazily to avoid loading task definitions when the
        # dispatcher module is imported.
        from app.workers.tasks import send_webhook

        # Convert the UUID to a string before passing it to Taskiq.
        await send_webhook.kiq(delivery_id=str(delivery_id))
