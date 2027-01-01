"""
Authentication API endpoints.

Handles user registration, login, token refresh,
and logout operations.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import RateLimiterDependency, enforce_authenticated_rate_limit
from app.config import settings
from app.db.session import get_db_session
from app.schemas.auth import LoginRequest, LogoutRequest, RefreshRequest, TokenResponse
from app.schemas.user import UserCreate
from app.services.auth import AuthService

logger = logging.getLogger(__name__)

router = APIRouter(
    dependencies=[
        Depends(enforce_authenticated_rate_limit),
    ],
)


# Database session dependency.
DatabaseSession = Annotated[
    AsyncSession,
    Depends(get_db_session),
]

# //* Note: Annotated - attach additional metadata to an existing type without changing the underlying type.


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    user_data: UserCreate,
    session: DatabaseSession,
) -> TokenResponse:
    """Register a new user and return authentication tokens."""

    auth_service = AuthService(session)

    return await auth_service.register(user_data)


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
)
async def login(
    credentials: LoginRequest,
    session: DatabaseSession,
    request: Request,
    rate_limiter: RateLimiterDependency,
) -> TokenResponse:
    """Authenticate a user and return authentication tokens."""

    client_ip = request.client.host if request.client is not None else "unknown"

    rate_limit_key = f"rate_limit:login:{client_ip}:{credentials.email}"

    try:
        decision = await rate_limiter.check(
            key=rate_limit_key,
            limit=settings.login_rate_limit_attempts,
            window_seconds=settings.login_rate_limit_window_seconds,
        )
    except RedisError:
        logger.exception("Redis unavailable while checking login rate limit.")

        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Login service temporarily unavailable.",
        ) from None

    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please try again later.",
            headers={"Retry-After": str(decision.retry_after)},
        )

    auth_service = AuthService(session)

    return await auth_service.login(credentials)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
)
async def refresh(
    request: RefreshRequest,
    session: DatabaseSession,
) -> TokenResponse:
    """Rotate the refresh token and issue a new token pair."""

    auth_service = AuthService(session)

    return await auth_service.refresh(request.refresh_token)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def logout(
    request: LogoutRequest,
    session: DatabaseSession,
) -> Response:
    """Revoke the refresh-token family and log out the user."""

    auth_service = AuthService(session)

    await auth_service.logout(request.refresh_token)

    return Response(status_code=status.HTTP_204_NO_CONTENT)
