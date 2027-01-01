"""
Webhook management API endpoints.

This module exposes endpoints for registering, retrieving,
updating, and deactivating organization webhooks.

It also provides endpoints for viewing webhook delivery
history and manually retrying failed deliveries.

Business logic and database operations are delegated
to the WebhookService.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import (
    enforce_authenticated_rate_limit,
    get_current_active_user,
)
from app.db.models import User
from app.db.session import get_db_session
from app.schemas.webhook_delivery import DeliveryStatus, WebhookDeliveryResponse
from app.schemas.webhook_endpoint import (
    WebhookEndpointCreate,
    WebhookEndpointCreatedResponse,
    WebhookEndpointResponse,
    WebhookEndpointUpdate,
)
from app.services.webhook import WebhookService
from app.workers.dispatcher import TaskiqJobDispatcher

# ---------------------------------------------------------
# Router and shared dependencies
# ---------------------------------------------------------

router = APIRouter(
    dependencies=[
        Depends(enforce_authenticated_rate_limit),
    ],
)


DatabaseSession = Annotated[
    AsyncSession,
    Depends(get_db_session),
]


CurrentActiveUser = Annotated[
    User,
    Depends(get_current_active_user),
]


# ---------------------------------------------------------
# Webhook endpoints
# ---------------------------------------------------------


@router.post(
    "/{organization_id}/webhooks",
    response_model=WebhookEndpointCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_webhook(
    organization_id: UUID,
    webhook_data: WebhookEndpointCreate,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> WebhookEndpointCreatedResponse:
    """
    Register a new webhook endpoint for an organization.

    Only organization administrators can register webhooks.

    The signing secret is returned only once during creation.
    """

    webhook_service = WebhookService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    endpoint, secret = await webhook_service.create_webhook(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        webhook_data=webhook_data,
    )

    return WebhookEndpointCreatedResponse(
        endpoint=WebhookEndpointResponse.model_validate(endpoint),
        secret=secret,
    )


@router.get(
    "/{organization_id}/webhooks",
    response_model=list[WebhookEndpointResponse],
    status_code=status.HTTP_200_OK,
)
async def get_webhooks(
    organization_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> list[WebhookEndpointResponse]:
    """Retrieve all webhook endpoints belonging to an organization."""

    webhook_service = WebhookService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    endpoints = await webhook_service.get_webhooks(
        actor_user_id=current_user.id,
        organization_id=organization_id,
    )

    return [WebhookEndpointResponse.model_validate(endpoint) for endpoint in endpoints]


@router.patch(
    "/{organization_id}/webhooks/{webhook_id}",
    response_model=WebhookEndpointResponse,
    status_code=status.HTTP_200_OK,
)
async def update_webhook(
    organization_id: UUID,
    webhook_id: UUID,
    webhook_data: WebhookEndpointUpdate,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> WebhookEndpointResponse:
    """Update an existing organization webhook."""

    webhook_service = WebhookService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    endpoint = await webhook_service.update_webhook(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        webhook_id=webhook_id,
        webhook_data=webhook_data,
    )

    return WebhookEndpointResponse.model_validate(endpoint)


@router.delete(
    "/{organization_id}/webhooks/{webhook_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_webhook(
    organization_id: UUID,
    webhook_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> Response:
    """
    Deactivate an organization webhook.

    Delivery history is preserved because the service performs
    a soft deactivation rather than physically deleting the row.
    """

    webhook_service = WebhookService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    await webhook_service.delete_webhook(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        webhook_id=webhook_id,
    )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{organization_id}/webhooks/{webhook_id}/deliveries",
    response_model=list[WebhookDeliveryResponse],
    status_code=status.HTTP_200_OK,
)
async def get_webhook_deliveries(
    organization_id: UUID,
    webhook_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
    delivery_status: Annotated[
        DeliveryStatus | None,
        Query(alias="status"),
    ] = None,
) -> list[WebhookDeliveryResponse]:
    """
    Retrieve delivery history for a webhook endpoint.

    Optionally filter deliveries by their current status.

    Example:
        GET /api/v1/organizations/{organization_id}/webhooks/
            {webhook_id}/deliveries?status=failed
    """

    webhook_service = WebhookService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    deliveries = await webhook_service.get_deliveries(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        webhook_id=webhook_id,
        status=delivery_status,
    )

    return [WebhookDeliveryResponse.model_validate(delivery) for delivery in deliveries]


@router.post(
    "/{organization_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/retry",
    response_model=WebhookDeliveryResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_webhook_delivery(
    organization_id: UUID,
    webhook_id: UUID,
    delivery_id: UUID,
    current_user: CurrentActiveUser,
    session: DatabaseSession,
) -> WebhookDeliveryResponse:
    """
    Manually retry a failed webhook delivery.

    Only organization administrators can retry failed deliveries.

    The service commits the database transaction before
    dispatching the background job.
    """

    webhook_service = WebhookService(
        session=session,
        job_dispatcher=TaskiqJobDispatcher(),
    )

    delivery = await webhook_service.retry_delivery(
        actor_user_id=current_user.id,
        organization_id=organization_id,
        webhook_id=webhook_id,
        delivery_id=delivery_id,
    )

    return WebhookDeliveryResponse.model_validate(delivery)
