"""ASGI middleware for structured HTTP request logging."""

import logging
import re
import time
from uuid import UUID, uuid4

from jwt import InvalidTokenError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import (
    organization_id_var,
    request_id_var,
    user_id_var,
)
from app.core.security import decode_token

logger = logging.getLogger("app.request")

_ORG_PATH_PATTERN = re.compile(r"/api/v1/organizations/([0-9a-fA-F-]{36})(?:/|$)")
_MAX_REQUEST_ID_LENGTH = 128


def _extract_request_id(headers: list[tuple[bytes, bytes]]) -> str:
    """Return a safe inbound X-Request-ID header or generate a new UUID."""
    for name, value in headers:
        if name.lower() == b"x-request-id":
            candidate = value.decode("latin-1").strip()
            if (
                candidate
                and len(candidate) <= _MAX_REQUEST_ID_LENGTH
                and all(32 <= ord(ch) <= 126 for ch in candidate)
            ):
                return candidate
    return str(uuid4())


def _extract_organization_id(scope: Scope, path: str) -> str | None:
    """Extract organization UUID from route path params or URL path."""
    path_params = scope.get("path_params")
    if isinstance(path_params, dict):
        raw_org_id = path_params.get("organization_id")
        if raw_org_id is not None:
            try:
                return str(UUID(str(raw_org_id)))
            except ValueError:
                return None

    match = _ORG_PATH_PATTERN.search(path)
    if match is None:
        return None

    try:
        return str(UUID(match.group(1)))
    except ValueError:
        return None


def _extract_user_id(scope: Scope, headers: list[tuple[bytes, bytes]]) -> str | None:
    """Extract verified user UUID from request state or Bearer access token."""
    state = scope.get("state")
    if isinstance(state, dict) and state.get("user_id") is not None:
        return str(state["user_id"])

    for name, value in headers:
        if name.lower() != b"authorization":
            continue
        raw_header = value.decode("latin-1").strip()
        if not raw_header.lower().startswith("bearer "):
            return None
        token = raw_header[7:].strip()
        if not token:
            return None
        try:
            payload = decode_token(token, expected_type="access")
            return str(UUID(str(payload["sub"])))
        except (InvalidTokenError, KeyError, TypeError, ValueError):
            return None

    return None


class RequestLoggingMiddleware:
    """Log one structured JSON event per HTTP request and echo X-Request-ID."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers: list[tuple[bytes, bytes]] = list(scope.get("headers", []))
        method: str = str(scope.get("method", ""))
        path: str = str(scope.get("path", ""))

        request_id = _extract_request_id(headers)
        user_id = _extract_user_id(scope, headers)
        organization_id = _extract_organization_id(scope, path)

        request_id_token = request_id_var.set(request_id)
        user_id_token = user_id_var.set(user_id)
        org_id_token = organization_id_var.set(organization_id)

        state = scope.setdefault("state", {})
        if isinstance(state, dict):
            state["request_id"] = request_id

        status_code = 500
        start_time = time.perf_counter()
        request_failed = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
                response_headers = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() != b"x-request-id"
                ]
                response_headers.append((b"x-request-id", request_id.encode("latin-1")))
                message["headers"] = response_headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            request_failed = True
            raise
        finally:
            latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
            # Re-read in case routing or dependencies populated values during the request.
            final_org_id = _extract_organization_id(scope, path) or organization_id
            final_user_id = _extract_user_id(scope, headers) or user_id
            organization_id_var.set(final_org_id)
            user_id_var.set(final_user_id)

            extra: dict[str, object] = {
                "request_id": request_id,
                "method": method,
                "path": path,
                "status_code": status_code,
                "latency_ms": latency_ms,
                "user_id": final_user_id,
                "organization_id": final_org_id,
            }

            if request_failed:
                logger.error("HTTP request failed", extra=extra)
            else:
                logger.info("HTTP request completed", extra=extra)

            request_id_var.reset(request_id_token)
            user_id_var.reset(user_id_token)
            organization_id_var.reset(org_id_token)
