class ServiceError(Exception):
    """Base exception for application service-layer errors."""

    def __init__(self, message: str, *, code: str) -> None:
        self.message = message
        self.code = code
        super().__init__(message)


class NotFoundError(ServiceError):
    """Raised when a requested resource cannot be found."""

    def __init__(
        self,
        message: str = "Resource not found.",
        *,
        code: str = "RESOURCE_NOT_FOUND",
    ) -> None:
        super().__init__(message, code=code)


class ForbiddenError(ServiceError):
    """Raised when a user cannot perform an operation."""

    def __init__(
        self,
        message: str = "You do not have permission to perform this operation.",
        *,
        code: str = "FORBIDDEN",
    ) -> None:
        super().__init__(message, code=code)


class ConflictError(ServiceError):
    """Raised when an operation conflicts with existing state."""

    def __init__(
        self,
        message: str = "The operation conflicts with the current resource state.",
        *,
        code: str = "CONFLICT",
    ) -> None:
        super().__init__(message, code=code)


class UnauthorizedError(ServiceError):
    """Raised when authentication credentials are invalid or missing."""

    def __init__(
        self,
        message: str = "Authentication is required.",
        *,
        code: str = "UNAUTHORIZED",
    ) -> None:
        super().__init__(message, code=code)
