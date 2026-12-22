"""Typed exception hierarchy raised by the PayFlow Python SDK client."""

from typing import Any


class PayFlowSDKError(Exception):
    """Base error raised for PayFlow SDK communication and API failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details or {}
        super().__init__(message)


class PayFlowSDKAuthError(PayFlowSDKError):
    """Raised when JWT or X-API-Key authentication fails (401/403)."""


class PayFlowSDKAPIError(PayFlowSDKError):
    """Raised on validation, conflict, or server-side PayFlow API error responses."""
