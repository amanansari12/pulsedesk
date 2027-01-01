"""
Central API router for version 1 endpoints.

All individual API routers are registered here.
"""

from fastapi import APIRouter

from app.api.v1.auth import router as auth_router
from app.api.v1.organizations import router as organizations_router

api_router = APIRouter(prefix="/api/v1")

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
