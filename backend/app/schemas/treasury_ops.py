"""Pydantic schemas for fiscal period close, treasury sweep, statements, and checkout 3DS2."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, field_validator

from app.core.constants import Currency
from app.core.money import to_decimal
from app.schemas.common import PayFlowBaseSchema


class PeriodOpenRequest(PayFlowBaseSchema):
    """Open a new fiscal accounting period."""

    period_code: str = Field(..., min_length=4, max_length=20)
    start_date: date
    end_date: date


class PeriodTransitionRequest(PayFlowBaseSchema):
    """Soft-close or hard-lock a fiscal accounting period."""

    target_status: Literal["open", "soft_closed", "hard_locked"]
    trial_balance_digest: str | None = Field(default=None, max_length=128)


class AccountingPeriodResponse(PayFlowBaseSchema):
    """Serialized fiscal accounting period state."""

    period_code: str
    start_date: date
    end_date: date
    status: str
    checklist_completed: dict[str, bool]
    certification_hash: str | None = None
    closed_by: str | None = None
    closed_at: datetime | None = None


class TreasuryPoolInput(PayFlowBaseSchema):
    """Pool input for automated zero-balance sweep simulation."""

    account_code: str = Field(..., min_length=2, max_length=64)
    current_balance: Decimal = Field(..., ge=Decimal("0"))
    target_minimum_balance: Decimal = Field(..., ge=Decimal("0"))
    target_maximum_balance: Decimal = Field(..., ge=Decimal("0"))
    is_hub: bool = False

    @field_validator(
        "current_balance", "target_minimum_balance", "target_maximum_balance", mode="before"
    )
    @classmethod
    def reject_pool_floats(cls, value: Any) -> Decimal:
        """Disallow raw float inputs for treasury pool balances."""
        if isinstance(value, float):
            raise ValueError("Treasury pool balances must be provided as Decimal or string.")
        return to_decimal(value)


class TreasurySweepRequest(PayFlowBaseSchema):
    """Execute treasury sweep rebalance across hub/spoke clearing pools."""

    currency: Currency = Currency.USD
    pools: list[TreasuryPoolInput] = Field(..., min_length=2)


class SweepTransferResponse(PayFlowBaseSchema):
    """Single treasury transfer instruction."""

    transfer_reference: str
    source_account_code: str
    target_account_code: str
    amount: Decimal
    currency: str
    reason: str


class TreasurySweepResponse(PayFlowBaseSchema):
    """Treasury zero-balance sweep rebalance report."""

    run_reference: str
    currency: str
    executed_at: datetime
    transfers_count: int
    total_volume_moved: Decimal
    instructions: list[SweepTransferResponse]
    unfunded_deficits: list[str]


class StatementParseRequest(PayFlowBaseSchema):
    """Parse BAI2 or SWIFT MT940 simulated bank statement payload."""

    statement_format: Literal["bai2", "mt940"]
    raw_content: str = Field(..., min_length=10)


class StatementTransactionResponse(PayFlowBaseSchema):
    """Parsed statement line response."""

    line_number: int
    value_date: date
    direction: str
    type_code: str
    amount: Decimal
    bank_reference: str
    customer_reference: str
    narrative: str


class StatementParseResponse(PayFlowBaseSchema):
    """Parsed statement envelope with continuity validation."""

    format_name: str
    statement_reference: str
    account_identifier: str
    currency: str
    as_of_date: date
    opening_balance: Decimal
    closing_balance: Decimal
    total_credits: Decimal
    total_debits: Decimal
    computed_closing_balance: Decimal
    balance_checksum_valid: bool
    transactions: list[StatementTransactionResponse]


class CheckoutLineItemInput(PayFlowBaseSchema):
    """Checkout basket line item input."""

    sku: str = Field(..., min_length=1, max_length=64)
    description: str = Field(..., min_length=1, max_length=255)
    quantity: int = Field(..., ge=1, le=10000)
    unit_price: Decimal = Field(..., gt=Decimal("0"))

    @field_validator("unit_price", mode="before")
    @classmethod
    def reject_price_float(cls, value: Any) -> Decimal:
        """Disallow floats on checkout unit prices."""
        if isinstance(value, float):
            raise ValueError("Unit price must be provided as Decimal or string.")
        return to_decimal(value)


class CheckoutSessionCreateRequest(PayFlowBaseSchema):
    """Create a hosted checkout session with basket items and optional 3DS2 threshold."""

    merchant_id: str = Field(..., min_length=4, max_length=64)
    currency: Currency = Currency.USD
    line_items: list[CheckoutLineItemInput] = Field(..., min_length=1)
    tax_amount: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    shipping_amount: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    ttl_minutes: int = Field(default=30, ge=1, le=1440)
    three_ds_threshold: Decimal = Field(default=Decimal("250.00"), ge=Decimal("0"))
    idempotency_key: str | None = Field(default=None, max_length=128)

    @field_validator("tax_amount", "shipping_amount", "three_ds_threshold", mode="before")
    @classmethod
    def reject_checkout_floats(cls, value: Any) -> Decimal:
        """Disallow floats on checkout tax, shipping, and threshold fields."""
        if isinstance(value, float):
            raise ValueError("Checkout monetary values must be Decimal or string.")
        return to_decimal(value)


class CheckoutThreeDSStartRequest(PayFlowBaseSchema):
    """Initiate simulated 3DS2 challenge."""

    simulated_otp: str = Field(default="654321", min_length=4, max_length=16)


class CheckoutThreeDSVerifyRequest(PayFlowBaseSchema):
    """Submit simulated 3DS2 OTP challenge response."""

    submitted_otp: str = Field(..., min_length=4, max_length=16)


class CheckoutCompleteRequest(PayFlowBaseSchema):
    """Complete authorized checkout session with a captured payment reference."""

    payment_reference: str = Field(..., min_length=4, max_length=64)


class CheckoutSessionResponse(PayFlowBaseSchema):
    """Serialized hosted checkout session with optional 3DS status."""

    session_reference: str
    merchant_id: str
    customer_user_id: str | None = None
    currency: str
    subtotal_amount: Decimal
    tax_amount: Decimal
    shipping_amount: Decimal
    total_amount: Decimal
    status: str
    require_3ds: bool
    created_at: datetime
    expires_at: datetime
    payment_reference: str | None = None
    acs_transaction_id: str | None = None
    challenge_status: str | None = None
