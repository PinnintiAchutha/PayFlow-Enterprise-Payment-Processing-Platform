"""Pydantic schemas for virtual wallets, balance operations, transfers, and statements."""

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, field_validator

from app.core.constants import Currency, WalletStatus
from app.core.money import to_decimal
from app.schemas.common import PayFlowBaseSchema


class WalletCreateRequest(PayFlowBaseSchema):
    """Create a simulated virtual wallet."""

    currency: Currency = Currency.USD
    wallet_type: Literal["customer", "merchant"] = "customer"
    merchant_id: str | None = Field(default=None, max_length=36)
    daily_limit: Decimal = Field(default=Decimal("10000.00"), gt=Decimal("0"))
    monthly_limit: Decimal = Field(default=Decimal("100000.00"), gt=Decimal("0"))

    @field_validator("daily_limit", "monthly_limit", mode="before")
    @classmethod
    def reject_float_limits(cls, value: Any) -> Decimal:
        """Disallow raw floats for wallet limits."""
        if isinstance(value, float):
            raise ValueError("Monetary limits must be provided as Decimal or string.")
        return to_decimal(value)


class WalletOperationRequest(PayFlowBaseSchema):
    """Simulated wallet credit or debit request."""

    amount: Decimal = Field(..., gt=Decimal("0"))
    description: str = Field(default="Wallet balance adjustment", min_length=2, max_length=255)
    related_reference: str | None = Field(default=None, max_length=64)

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_amount(cls, value: Any) -> Decimal:
        """Disallow raw floats."""
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as Decimal or string.")
        return to_decimal(value)


class WalletTransferRequest(PayFlowBaseSchema):
    """Atomic peer-to-peer or merchant virtual wallet transfer request."""

    source_wallet_id: str = Field(..., min_length=10, max_length=36)
    destination_wallet_id: str = Field(..., min_length=10, max_length=36)
    amount: Decimal = Field(..., gt=Decimal("0"))
    description: str = Field(default="Wallet transfer", min_length=2, max_length=255)

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_transfer(cls, value: Any) -> Decimal:
        """Disallow raw floats."""
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as Decimal or string.")
        return to_decimal(value)


class WalletLimitsUpdateRequest(PayFlowBaseSchema):
    """Update daily and monthly spending ceilings."""

    daily_limit: Decimal = Field(..., gt=Decimal("0"))
    monthly_limit: Decimal = Field(..., gt=Decimal("0"))

    @field_validator("daily_limit", "monthly_limit", mode="before")
    @classmethod
    def reject_float_limit_updates(cls, value: Any) -> Decimal:
        """Disallow raw floats."""
        if isinstance(value, float):
            raise ValueError("Monetary limits must be provided as Decimal or string.")
        return to_decimal(value)


class WalletStatusUpdateRequest(PayFlowBaseSchema):
    """Freeze, activate, or close a virtual wallet."""

    status: WalletStatus


class WalletResponse(PayFlowBaseSchema):
    """Virtual wallet balance and limit summary."""

    id: str
    wallet_reference: str
    owner_user_id: str
    merchant_id: str | None = None
    wallet_type: str
    currency: str
    status: WalletStatus | str
    available_balance: Decimal
    pending_balance: Decimal
    daily_limit: Decimal
    monthly_limit: Decimal
    version: int
    created_at: datetime


class WalletTransactionResponse(PayFlowBaseSchema):
    """Single immutable wallet ledger entry."""

    id: str
    wallet_id: str
    reference: str
    operation_type: str
    amount: Decimal
    currency: str
    balance_before: Decimal
    balance_after: Decimal
    related_reference: str | None = None
    description: str
    created_at: datetime


class WalletStatementResponse(PayFlowBaseSchema):
    """Periodic virtual wallet statement with opening/closing balances and totals."""

    wallet: WalletResponse
    period_start: datetime
    period_end: datetime
    total_credits: Decimal
    total_debits: Decimal
    closing_balance: Decimal
    entries: list[WalletTransactionResponse]
