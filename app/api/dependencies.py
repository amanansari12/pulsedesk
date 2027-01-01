"""
Shared dependencies used by API endpoints.

Provides database sessions, Redis clients, and authentication
dependencies for identifying and validating the current user.
"""

import logging
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.rate_limiter import RateLimiter
from app.core.security import decode_token
from app.db.models import OrganizationMember, OrganizationRole, User
from app.db.session import get_db_session
from app.repositories.organization_member import OrganizationMemberRepository
from app.repositories.user import UserRepository
from app.services.cache import CacheService

# ---------------------------------------------------------
# Shared dependencies
# ---------------------------------------------------------
logger = logging.getLogger(__name__)


def get_redis_client(request: Request) -> Redis:
    """
    Retrieve the application-wide Redis client.

    Args:
        request: Current FastAPI request.

    Returns:
        Redis: Shared asynchronous Redis client.
    """

    return request.app.state.redis


def get_cache_service(
    redis_client: Annotated[Redis, Depends(get_redis_client)],
) -> CacheService:
    """Provide a CacheService using the shared application Redis client."""

    return CacheService(redis_client)


def get_rate_limiter(
    redis_client: Annotated[Redis, Depends(get_redis_client)],
) -> RateLimiter:
    """Provide a Redis-backed rate limiter."""

    return RateLimiter(redis_client)


RateLimiterDependency = Annotated[
    RateLimiter,
    Depends(get_rate_limiter),
]


# Reusable database session dependency.
DatabaseSession = Annotated[
    AsyncSession,
    Depends(get_db_session),
]

CacheDependency = Annotated[
    CacheService,
    Depends(get_cache_service),
]


# ---------------------------------------------------------
# Authentication dependencies
# ---------------------------------------------------------

# //* HTTPBearer: Extracts the Bearer token from the Authorization header.
# auto_error=False allows us to handle missing credentials ourselves.
bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Depends(bearer_scheme),
    ],
    session: DatabaseSession,
) -> User:
    """
    Authenticate the request using its JWT access token.

    Validates the token and retrieves the corresponding user
    from the database.

    Args:
        credentials: Bearer credentials extracted from the request.
        session: Asynchronous database session.

    Returns:
        User: Authenticated user.

    Raises:
        HTTPException: If credentials or the user are invalid.
    """

    # Step 1: Ensure that the request contains a Bearer token.
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        # Step 2: Decode and validate the JWT access token.
        payload = decode_token(
            credentials.credentials,
            expected_type="access",
        )

        # Step 3: Extract the user's UUID from the token subject.
        user_id = UUID(payload["sub"])

    except (
        InvalidTokenError,
        KeyError,
        TypeError,
        ValueError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    # Step 4: Retrieve the user from PostgreSQL.
    user_repository = UserRepository(session)
    user = await user_repository.get_by_id(user_id)

    # Step 5: Ensure that the user still exists.
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Step 6: Finish the read-only authentication transaction.
    #
    # SQLAlchemy automatically starts a transaction when the
    # repository executes its SELECT query.
    #
    # We commit this read-only transaction here so that service
    # methods can start their own transactions using session.begin().
    #
    # expire_on_commit=False in our session factory ensures that
    # already-loaded User attributes remain accessible after commit.
    await session.commit()

    return user


async def get_current_active_user(
    current_user: Annotated[
        User,
        Depends(get_current_user),
    ],
) -> User:
    """
    Ensure that the authenticated user has an active account.

    Args:
        current_user: User returned by get_current_user.

    Returns:
        User: Authenticated and active user.

    Raises:
        HTTPException: If the user account is inactive.
    """

    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is inactive.",
        )

    return current_user


async def enforce_authenticated_rate_limit(
    current_user: Annotated[
        User,
        Depends(get_current_active_user),
    ],
    rate_limiter: RateLimiterDependency,
) -> None:
    """Enforce the per-user authenticated API rate limit."""

    rate_limit_key = f"rate_limit:user:{current_user.id}"

    try:
        decision = await rate_limiter.check(
            key=rate_limit_key,
            limit=settings.rate_limit_per_second,
            window_seconds=settings.rate_limit_window_seconds,
        )
    except RedisError:
        logger.exception(
            "Redis unavailable while checking authenticated API rate limit. "
            "Allowing request because this limiter fails open."
        )
        return

    if not decision.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(decision.retry_after)},
        )


AuthenticatedRateLimitDependency = Annotated[
    None,
    Depends(enforce_authenticated_rate_limit),
]


async def get_current_organization_member(
    organization_id: UUID,
    current_user: Annotated[
        User,
        Depends(get_current_active_user),
    ],
    session: DatabaseSession,
) -> OrganizationMember:
    """
    Retrieve the current user's membership in the requested organization.

    This dependency ensures that an authenticated and active user belongs
    to the organization specified in the request URL.

    Args:
        organization_id: UUID of the organization being accessed.
        current_user: Authenticated and active user making the request.
        session: Database session used to query organization membership.

    Returns:
        OrganizationMember: The current user's membership record,
        including their role within the organization.

    Raises:
        HTTPException: 404 if the user is not a member of the organization.

    Note:
        Returning 404 instead of 403 prevents users from discovering
        organizations they do not belong to.
    """

    # Initialize the repository to retrieve the user's organization membership.
    membership_repository = OrganizationMemberRepository(session)

    # Check whether the current user belongs to the requested organization.
    membership = await membership_repository.get_by_user_and_organization(
        user_id=current_user.id,
        organization_id=organization_id,
    )

    # Return 404 if no membership exists to prevent exposing organization details.
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found.",
        )

    # Finish the read-only authorization transaction.
    # This allows the endpoint's service to start its own transaction.
    await session.commit()

    # Return the membership record for further authorization checks.
    return membership


def require_organization_roles(
    *allowed_roles: OrganizationRole,
):
    """
    Create a dependency that restricts access to specified organization roles.

    This dependency factory allows endpoints to define which organization
    roles are permitted to perform an operation.

    Args:
        *allowed_roles: One or more OrganizationRole values permitted
            to access the protected endpoint.

    Returns:
        A FastAPI dependency that verifies the current user's organization
        membership role and returns the membership record when authorized.

    Raises:
        HTTPException: 403 if the user's organization role is not permitted.

    Example:
        require_organization_roles(OrganizationRole.ADMIN)

        require_organization_roles(
            OrganizationRole.ADMIN,
            OrganizationRole.AGENT,
        )
    """

    async def role_checker(
        membership: Annotated[
            OrganizationMember,
            Depends(get_current_organization_member),
        ],
    ) -> OrganizationMember:
        """
        Verify that the current user's organization role is permitted.

        Args:
            membership: Membership record resolved by the organization
                membership dependency.

        Returns:
            OrganizationMember: The membership record if the role is allowed.

        Raises:
            HTTPException: 403 if the user's role is not in the allowed roles.
        """

        # Reject the request if the user's role is not among the permitted roles.
        if membership.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient organization permissions.",
            )

        # Return the membership so the endpoint can access the user's role.
        return membership

    # Return the dependency for FastAPI to execute during request processing.
    return role_checker
