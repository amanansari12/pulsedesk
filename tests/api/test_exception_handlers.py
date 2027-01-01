"""Tests for centralized API exception handlers."""

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.exception_handlers import register_exception_handlers
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceError,
)


def create_test_app(exception: Exception) -> FastAPI:
    """Create a test application that raises the supplied exception."""

    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/test")
    async def raise_exception() -> None:
        raise exception

    return app


def test_not_found_exception_handler() -> None:
    """Verify that NotFoundError produces a 404 response."""

    app = create_test_app(NotFoundError("Ticket not found.", code="TICKET_NOT_FOUND"))

    with TestClient(app) as client:
        response = client.get("/test")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "TICKET_NOT_FOUND",
            "message": "Ticket not found.",
        }
    }


def test_forbidden_exception_handler() -> None:
    """Verify that ForbiddenError produces a 403 response."""

    app = create_test_app(
        ForbiddenError(
            "You cannot delete this ticket.",
            code="TICKET_DELETE_FORBIDDEN",
        )
    )

    with TestClient(app) as client:
        response = client.get("/test")

    assert response.status_code == 403
    assert response.json() == {
        "error": {
            "code": "TICKET_DELETE_FORBIDDEN",
            "message": "You cannot delete this ticket.",
        }
    }


def test_conflict_exception_handler() -> None:
    """Verify that ConflictError produces a 409 response."""

    app = create_test_app(
        ConflictError(
            "Email already registered.",
            code="EMAIL_ALREADY_REGISTERED",
        )
    )

    with TestClient(app) as client:
        response = client.get("/test")

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "EMAIL_ALREADY_REGISTERED",
            "message": "Email already registered.",
        }
    }


def test_service_exception_handler() -> None:
    """Verify that a generic ServiceError produces a 400 response."""

    app = create_test_app(
        ServiceError(
            "Invalid operation.",
            code="INVALID_OPERATION",
        )
    )

    with TestClient(app) as client:
        response = client.get("/test")

    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "INVALID_OPERATION",
            "message": "Invalid operation.",
        }
    }


def test_unexpected_exception_handler() -> None:
    """Verify that unexpected exceptions produce a safe 500 response."""

    app = create_test_app(RuntimeError("Internal database connection details."))

    with TestClient(
        app,
        raise_server_exceptions=False,
    ) as client:
        response = client.get("/test")

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "INTERNAL_SERVER_ERROR",
            "message": "An unexpected error occurred.",
        }
    }

    # Internal exception details must not be exposed to the API client.
    assert "Internal database connection details." not in response.text


def test_http_exception_handler() -> None:
    """Verify that HTTPException uses the standard error format."""

    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/test")
    async def raise_exception() -> None:
        raise HTTPException(
            status_code=401,
            detail="Authentication credentials were not provided.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    with TestClient(app) as client:
        response = client.get("/test")

    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": "UNAUTHORIZED",
            "message": "Authentication credentials were not provided.",
        }
    }

    assert response.headers["www-authenticate"] == "Bearer"


def test_validation_exception_handler() -> None:
    """Verify that request validation errors use the standard format."""

    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/test")
    async def test_endpoint(value: int) -> dict[str, int]:
        return {"value": value}

    with TestClient(app) as client:
        response = client.get("/test?value=invalid")

    assert response.status_code == 422
    assert response.json() == {
        "error": {
            "code": "VALIDATION_ERROR",
            "message": "Request validation failed.",
        }
    }
