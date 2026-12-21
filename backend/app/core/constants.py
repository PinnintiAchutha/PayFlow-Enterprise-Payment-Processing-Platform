"""Domain constants and enumerations used across PayFlow."""

from decimal import Decimal
from enum import StrEnum


class Environment(StrEnum):
    """Deployment environment modes."""

    DEVELOPMENT = "development"
    TESTING = "testing"
    STAGING = "staging"
    PRODUCTION = "production"


class UserRole(StrEnum):
    """Standard RBAC roles."""

    SUPER_ADMIN = "super_admin"
    ADMIN = "admin"
    RISK_ANALYST = "risk_analyst"
    FINANCE_OPERATOR = "finance_operator"
    MERCHANT = "merchant"
    CUSTOMER = "customer"
    AUDITOR = "auditor"


class MerchantStatus(StrEnum):
    """Merchant onboarding and verification lifecycle."""

    PENDING_VERIFICATION = "pending_verification"
    UNDER_REVIEW = "under_review"
    VERIFIED = "verified"
    SUSPENDED = "suspended"
    REJECTED = "rejected"


class WalletStatus(StrEnum):
    """Virtual wallet states."""

    ACTIVE = "active"
    FROZEN = "frozen"
    CLOSED = "closed"


class Currency(StrEnum):
    """Supported ISO-4217 currencies."""

    USD = "USD"
    EUR = "EUR"
    GBP = "GBP"
    INR = "INR"
    JPY = "JPY"
    CAD = "CAD"
    AUD = "AUD"
    SGD = "SGD"


CURRENCY_MINOR_UNITS: dict[Currency, int] = {
    Currency.USD: 2,
    Currency.EUR: 2,
    Currency.GBP: 2,
    Currency.INR: 2,
    Currency.JPY: 0,
    Currency.CAD: 2,
    Currency.AUD: 2,
    Currency.SGD: 2,
}

CURRENCY_SYMBOLS: dict[Currency, str] = {
    Currency.USD: "$",
    Currency.EUR: "€",
    Currency.GBP: "£",
    Currency.INR: "₹",
    Currency.JPY: "¥",
    Currency.CAD: "C$",
    Currency.AUD: "A$",
    Currency.SGD: "S$",
}


class PaymentMethod(StrEnum):
    """Simulated payment instruments (no real card PANs or CVVs)."""

    SIMULATED_CARD = "simulated_card"
    WALLET = "wallet"
    SIMULATED_BANK_TRANSFER = "simulated_bank_transfer"
    SIMULATED_UPI = "simulated_upi"


class PaymentStatus(StrEnum):
    """Payment processing lifecycle states."""

    INITIATED = "initiated"
    AUTHORIZED = "authorized"
    CAPTURED = "captured"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PARTIALLY_REFUNDED = "partially_refunded"
    REFUNDED = "refunded"


class TransactionType(StrEnum):
    """Financial transaction categories."""

    PAYMENT = "payment"
    REFUND = "refund"
    WALLET_TOPUP = "wallet_topup"
    WALLET_WITHDRAWAL = "wallet_withdrawal"
    WALLET_TRANSFER = "wallet_transfer"
    SETTLEMENT = "settlement"
    FEE = "fee"
    ADJUSTMENT = "adjustment"


class TransactionStatus(StrEnum):
    """Transaction processing and reconciliation statuses."""

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    REVERSED = "reversed"
    CANCELLED = "cancelled"


class RefundStatus(StrEnum):
    """Refund lifecycle states."""

    REQUESTED = "requested"
    APPROVED = "approved"
    PROCESSING = "processing"
    COMPLETED = "completed"
    REJECTED = "rejected"
    FAILED = "failed"


class LedgerDirection(StrEnum):
    """Double-entry accounting posting direction."""

    DEBIT = "debit"
    CREDIT = "credit"


class FraudAlertStatus(StrEnum):
    """Fraud alert investigation workflow states."""

    OPEN = "open"
    INVESTIGATING = "investigating"
    ESCALATED = "escalated"
    CONFIRMED_FRAUD = "confirmed_fraud"
    FALSE_POSITIVE = "false_positive"
    RESOLVED = "resolved"


class RiskLevel(StrEnum):
    """Risk scoring severity buckets."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class SettlementStatus(StrEnum):
    """Merchant settlement batch states."""

    SCHEDULED = "scheduled"
    PROCESSING = "processing"
    SETTLED = "settled"
    FAILED = "failed"
    RETRYING = "retrying"
    CANCELLED = "cancelled"


class ReconciliationStatus(StrEnum):
    """Batch reconciliation states."""

    PENDING = "pending"
    MATCHED = "matched"
    DISCREPANCY = "discrepancy"
    RESOLVED = "resolved"


class NotificationChannel(StrEnum):
    """Notification delivery channels."""

    IN_APP = "in_app"
    WEBHOOK_SIM = "webhook_sim"
    EMAIL_SIM = "email_sim"


class NotificationStatus(StrEnum):
    """Notification delivery and read states."""

    UNREAD = "unread"
    READ = "read"
    ARCHIVED = "archived"


DEFAULT_PLATFORM_FEE_RATE = Decimal("0.0250")  # 2.50%
DEFAULT_FIXED_FEE = Decimal("0.30")
MIN_PAYMENT_AMOUNT = Decimal("0.50")
MAX_SINGLE_PAYMENT_AMOUNT = Decimal("1000000.00")

REQUEST_ID_HEADER = "X-Request-ID"
IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"
API_KEY_HEADER = "X-API-Key"
