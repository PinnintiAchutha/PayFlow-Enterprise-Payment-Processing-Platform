"""Pydantic schemas for payment initiation, capture, cancellation, and history."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import Field, field_validator

from app.core.constants import Currency, PaymentMethod, PaymentStatus
from app.core.money import to_decimal
from app.schemas.common import PayFlowBaseSchema


class PaymentInitiateRequest(PayFlowBaseSchema):
    """Request to initiate and authorize (and optionally auto-capture) a simulated payment."""

    merchant_id: str = Field(..., min_length=10, max_length=36)
    amount: Decimal = Field(..., gt=Decimal("0"))
    currency: Currency = Currency.USD
    payment_method: PaymentMethod = PaymentMethod.SIMULATED_CARD
    wallet_id: str | None = Field(default=None, max_length=36)
    simulated_token: str | None = Field(
        default="tok_sim_4242",
        max_length=80,
        description="Non-sensitive simulated instrument token (never real PAN/CVV).",
    )
    auto_capture: bool = True
    description: str | None = Field(default=None, max_length=255)
    metadata: dict[str, Any] = Field(default_factory=dict)
    simulate_outcome: str | None = Field(
        default=None,
        description="Optional QA simulation hook: 'decline', 'timeout', or 'insufficient'.",
    )

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_amount(cls, value: Any) -> Decimal:
        """Disallow raw float amounts before Pydantic coercion."""
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as string or Decimal, never float.")
        return to_decimal(value)


class PaymentCaptureRequest(PayFlowBaseSchema):
    """Request to capture an authorized payment (full or partial capture)."""

    amount: Decimal | None = Field(default=None, gt=Decimal("0"))

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_capture_amount(cls, value: Any) -> Decimal | None:
        """Disallow raw float amounts."""
        if value is None:
            return None
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as string or Decimal, never float.")
        return to_decimal(value)


class PaymentCancelRequest(PayFlowBaseSchema):
    """Request to cancel an initiated or uncaptured authorized payment."""

    reason: str = Field(default="Cancelled by requester", min_length=2, max_length=255)


class PaymentResponse(PayFlowBaseSchema):
    """Serialized payment state and financial breakdown."""

    id: str
    payment_reference: str
    idempotency_key: str | None = None
    merchant_id: str
    customer_user_id: str
    wallet_id: str | None = None
    amount: Decimal
    fee_amount: Decimal
    net_amount: Decimal
    captured_amount: Decimal
    refunded_amount: Decimal
    currency: str
    payment_method: str
    simulated_instrument_last4: str | None = None
    status: PaymentStatus | str
    gateway_reference: str | None = None
    failure_code: str | None = None
    failure_reason: str | None = None
    description: str | None = None
    authorized_at: datetime | None = None
    captured_at: datetime | None = None
    cancelled_at: datetime | None = None
    created_at: datetime


class BatchPaymentCSVRequest(PayFlowBaseSchema):
    """Request payload for bulk CSV simulated payment batch execution."""

    raw_csv: str = Field(..., min_length=10, max_length=500_000)
    dry_run: bool = False
    max_rows: int = Field(default=500, ge=1, le=2000)


class BatchRowOutcomeResponse(PayFlowBaseSchema):
    """Outcome summary for an individual row in a bulk CSV batch."""

    row_number: int
    succeeded: bool
    payment_reference: str | None = None
    amount: Decimal | None = None
    error_message: str | None = None


class BatchExecutionResponse(PayFlowBaseSchema):
    """Summary of bulk CSV batch validation or execution."""

    batch_reference: str
    dry_run: bool
    total_rows: int
    valid_rows: int
    succeeded_count: int
    failed_count: int
    total_accepted_amount: Decimal
    row_outcomes: list[BatchRowOutcomeResponse]


class FXQuoteRequest(PayFlowBaseSchema):
    """Request for a simulated Decimal-safe FX conversion quote."""

    amount: Decimal = Field(..., gt=Decimal("0"))
    source_currency: Currency
    target_currency: Currency
    spread_bps: int | None = Field(default=None, ge=0, le=2000)

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_fx_amount(cls, value: Any) -> Decimal:
        """Disallow raw float amounts before Pydantic coercion."""
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as string or Decimal, never float.")
        return to_decimal(value)


class FXQuoteResponse(PayFlowBaseSchema):
    """Immutable simulated FX conversion quote."""

    quote_reference: str
    source_currency: Currency
    target_currency: Currency
    source_amount: Decimal
    mid_rate: Decimal
    applied_rate: Decimal
    spread_bps: int
    gross_converted_amount: Decimal
    fx_fee_target_amount: Decimal
    net_converted_amount: Decimal
    expires_at: datetime
