"""Structured logging configuration with sensitive field redaction."""

import contextvars
import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

_request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
_user_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("user_id", default="-")

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "secret",
        "secret_key",
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "authorization",
        "card_number",
        "cvv",
        "pin",
    }
)

_TOKEN_PATTERN = re.compile(r"(Bearer\s+)[A-Za-z0-9\-_\.]+", re.IGNORECASE)


def set_request_context(request_id: str | None = None, user_id: str | None = None) -> None:
    """Bind request and user correlation identifiers to the active execution context."""
    if request_id is not None:
        _request_id_ctx.set(request_id)
    if user_id is not None:
        _user_id_ctx.set(user_id)


def clear_request_context() -> None:
    """Reset request and user context variables."""
    _request_id_ctx.set("-")
    _user_id_ctx.set("-")


def redact_sensitive_data(data: Any) -> Any:
    """Recursively mask sensitive keys and bearer tokens before logging."""
    if isinstance(data, dict):
        sanitized: dict[str, Any] = {}
        for key, value in data.items():
            if str(key).lower() in SENSITIVE_KEYS:
                sanitized[key] = "***REDACTED***"
            else:
                sanitized[key] = redact_sensitive_data(value)
        return sanitized
    if isinstance(data, list):
        return [redact_sensitive_data(item) for item in data]
    if isinstance(data, str):
        return _TOKEN_PATTERN.sub(r"\1***REDACTED***", data)
    return data


class ContextFilter(logging.Filter):
    """Inject correlation IDs into every LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id_ctx.get()
        record.user_id = _user_id_ctx.get()
        return True


class JsonLogFormatter(logging.Formatter):
    """Render log records as single-line structured JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive_data(record.getMessage()),
            "request_id": getattr(record, "request_id", "-"),
            "user_id": getattr(record, "user_id", "-"),
        }
        extra_data = getattr(record, "extra_data", None)
        if isinstance(extra_data, dict):
            payload["context"] = redact_sensitive_data(extra_data)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class TextLogFormatter(logging.Formatter):
    """Human-readable formatter for local development."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
        req_id = getattr(record, "request_id", "-")
        usr_id = getattr(record, "user_id", "-")
        msg = redact_sensitive_data(record.getMessage())
        base = f"{ts} | {record.levelname:<8} | req={req_id} user={usr_id} | {record.name}: {msg}"
        if record.exc_info:
            base = f"{base}\n{self.formatException(record.exc_info)}"
        return base


def configure_logging(level: str = "INFO", log_format: str = "json") -> None:
    """Configure root logger with structured JSON or text formatting."""
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(ContextFilter())
    if log_format == "text":
        handler.setFormatter(TextLogFormatter())
    else:
        handler.setFormatter(JsonLogFormatter())

    root_logger.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    """Retrieve a module-scoped logger."""
    return logging.getLogger(name)
