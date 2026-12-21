"""Centralized domain and HTTP exception hierarchy for PayFlow."""

from typing import Any


class PayFlowError(Exception):
    """Base exception for all structured PayFlow errors."""

    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"
    default_message: str = "An unexpected internal error occurred."

    def __init__(
        self,
        message: str | None = None,
        *,
        error_code: str | None = None,
        status_code: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.message = message or self.default_message
        if error_code is not None:
            self.error_code = error_code
        if status_code is not None:
            self.status_code = status_code
        self.details = details or {}
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        """Serialize exception into a safe API error dictionary."""
        return {
            "error_code": self.error_code,
            "message": self.message,
            "details": self.details,
        }


class ValidationError(PayFlowError):
    """Raised when business-rule validation fails."""

    status_code = 422
    error_code = "VALIDATION_ERROR"
    default_message = "Input or business rule validation failed."


class AuthenticationError(PayFlowError):
    """Raised when credentials or tokens are missing, expired, or invalid."""

    status_code = 401
    error_code = "AUTHENTICATION_FAILED"
    default_message = "Authentication failed."


class AccountLockedError(AuthenticationError):
    """Raised when an account is temporarily locked due to failed attempts."""

    status_code = 423
    error_code = "ACCOUNT_LOCKED"
    default_message = "Account is temporarily locked."


class AuthorizationError(PayFlowError):
    """Raised when an authenticated principal lacks required permissions."""

    status_code = 403
    error_code = "AUTHORIZATION_DENIED"
    default_message = "You do not have permission to perform this action."


class NotFoundError(PayFlowError):
    """Raised when a requested domain entity does not exist."""

    status_code = 404
    error_code = "RESOURCE_NOT_FOUND"
    default_message = "Requested resource was not found."


class ConflictError(PayFlowError):
    """Raised on state-transition or uniqueness conflicts."""

    status_code = 409
    error_code = "CONFLICT"
    default_message = "Operation conflicts with current resource state."


class IdempotencyConflictError(ConflictError):
    """Raised when an idempotency key is reused with a different request payload."""

    error_code = "IDEMPOTENCY_CONFLICT"
    default_message = "Idempotency key already used with a different request payload."


class InsufficientFundsError(PayFlowError):
    """Raised when a wallet or balance lacks sufficient available funds."""

    status_code = 400
    error_code = "INSUFFICIENT_FUNDS"
    default_message = "Insufficient available funds for this operation."


class LimitExceededError(PayFlowError):
    """Raised when a transaction, wallet, or refund limit is exceeded."""

    status_code = 400
    error_code = "LIMIT_EXCEEDED"
    default_message = "Configured financial limit has been exceeded."


class RateLimitExceededError(PayFlowError):
    """Raised when a client exceeds API rate limits."""

    status_code = 429
    error_code = "RATE_LIMIT_EXCEEDED"
    default_message = "Rate limit exceeded. Please retry later."


class GatewaySimulationError(PayFlowError):
    """Raised when the internal simulated gateway declines or fails a request."""

    status_code = 502
    error_code = "GATEWAY_ERROR"
    default_message = "Simulated payment gateway rejected or failed to process the request."


class FraudBlockedError(PayFlowError):
    """Raised when risk scoring automatically blocks a high-risk operation."""

    status_code = 403
    error_code = "FRAUD_BLOCKED"
    default_message = "Operation blocked by fraud and risk controls."


class ComplianceViolationError(PayFlowError):
    """Raised when an operation violates audit, KYC, or compliance policy."""

    status_code = 403
    error_code = "COMPLIANCE_VIOLATION"
    default_message = "Operation violates platform compliance policy."
