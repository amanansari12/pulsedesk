"""Tests for the application service-layer exception hierarchy."""

import pytest

from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceError,
)


def test_service_error_stores_message_and_code() -> None:
    """Verify that ServiceError stores its message and machine-readable code."""
    error = ServiceError("Something went wrong.", code="SERVICE_ERROR")

    # The exception should expose both values as attributes.
    assert error.message == "Something went wrong."
    assert error.code == "SERVICE_ERROR"

    # The built-in exception string should return the supplied message.
    assert str(error) == "Something went wrong."


def test_not_found_error_defaults() -> None:
    """Verify the default message and code of NotFoundError."""
    error = NotFoundError()

    assert error.message == "Resource not found."
    assert error.code == "RESOURCE_NOT_FOUND"


def test_not_found_error_custom_values() -> None:
    """Verify that NotFoundError accepts resource-specific messages and codes."""
    error = NotFoundError(
        "Ticket does not exist.",
        code="TICKET_NOT_FOUND",
    )

    assert error.message == "Ticket does not exist."
    assert error.code == "TICKET_NOT_FOUND"


def test_forbidden_error_defaults() -> None:
    """Verify the default message and code of ForbiddenError."""
    error = ForbiddenError()

    assert error.message == ("You do not have permission to perform this operation.")
    assert error.code == "FORBIDDEN"


def test_forbidden_error_custom_values() -> None:
    """Verify that ForbiddenError accepts operation-specific messages and codes."""
    error = ForbiddenError(
        "Only owners can delete organizations.",
        code="ORGANIZATION_DELETE_FORBIDDEN",
    )

    assert error.message == "Only owners can delete organizations."
    assert error.code == "ORGANIZATION_DELETE_FORBIDDEN"


def test_conflict_error_defaults() -> None:
    """Verify the default message and code of ConflictError."""
    error = ConflictError()

    assert error.message == ("The operation conflicts with the current resource state.")
    assert error.code == "CONFLICT"


def test_conflict_error_custom_values() -> None:
    """Verify that ConflictError accepts operation-specific messages and codes."""
    error = ConflictError(
        "Email already registered.",
        code="EMAIL_ALREADY_REGISTERED",
    )

    assert error.message == "Email already registered."
    assert error.code == "EMAIL_ALREADY_REGISTERED"


@pytest.mark.parametrize(
    "exception_class",
    [NotFoundError, ForbiddenError, ConflictError],
)
def test_specialized_exceptions_inherit_from_service_error(
    exception_class: type[ServiceError],
) -> None:
    """Verify that every specialized exception inherits from ServiceError."""
    # All specialized exceptions should be catchable through the base class.
    assert issubclass(exception_class, ServiceError)
