"""Structured JSON logging configuration and request log context."""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
user_id_var: ContextVar[str | None] = ContextVar("user_id", default=None)
organization_id_var: ContextVar[str | None] = ContextVar(
    "organization_id", default=None
)

_STRUCTURED_FIELDS = (
    "request_id",
    "method",
    "path",
    "status_code",
    "latency_ms",
    "user_id",
    "organization_id",
)


class JsonFormatter(logging.Formatter):
    """Format log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        context_values: dict[str, str | None] = {
            "request_id": request_id_var.get(),
            "user_id": user_id_var.get(),
            "organization_id": organization_id_var.get(),
        }

        for field in _STRUCTURED_FIELDS:
            value = getattr(record, field, None)
            if value is None and field in context_values:
                value = context_values[field]
            if value is not None:
                payload[field] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, separators=(",", ":"), default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging with a single structured JSON stdout handler."""
    root_logger = logging.getLogger()
    root_logger.setLevel(level.upper())

    for existing_handler in root_logger.handlers:
        if isinstance(existing_handler.formatter, JsonFormatter):
            return

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root_logger.handlers = [handler]
