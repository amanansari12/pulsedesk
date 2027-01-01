"""
Central API router for version 1 endpoints.

All individual API routers are registered here.
"""

from fastapi import APIRouter

from app.api.v1.auth import router as auth_router
from app.api.v1.comments import router as comments_router
from app.api.v1.organizations import router as organizations_router
from app.api.v1.sla import router as sla_router
from app.api.v1.tags import router as tags_router
from app.api.v1.tickets import router as ticket_router
from app.api.v1.webhooks import router as webhooks_router

api_router = APIRouter(prefix="/api/v1")

# Authentication Endpoints
api_router.include_router(
    auth_router,
    prefix="/auth",
    tags=["Authentication"],
)

# Organization and membership endpoints.
api_router.include_router(
    organizations_router,
    prefix="/organizations",
    tags=["Organizations"],
)

# Organization Ticket endpoints.
api_router.include_router(
    ticket_router,
    prefix="/organizations",
    tags=["Ticket"],
)

# Organization Ticket Comments endpoints.
api_router.include_router(
    comments_router,
    prefix="/organizations",
    tags=["Ticket Comments"],
)

# Organization Ticket Tags endpoints.
api_router.include_router(
    tags_router,
    prefix="/organizations",
    tags=["Ticket Tags"],
)

# Organization SLA policy endpoints.
api_router.include_router(
    sla_router,
    prefix="/organizations",
    tags=["SLA Policies"],
)

# Organization Webhook endpoints.
api_router.include_router(
    webhooks_router,
    prefix="/organizations",
    tags=["Webhooks"],
)
