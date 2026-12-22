"""Pydantic schemas for double-entry accounting accounts, journals, and trial balance."""

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, field_validator

from app.core.constants import Currency, LedgerDirection
from app.core.money import to_decimal
from app.schemas.common import PayFlowBaseSchema


class LedgerAccountCreateRequest(PayFlowBaseSchema):
    """Create a chart of accounts ledger account."""

    account_code: str = Field(..., min_length=3, max_length=48, pattern=r"^[A-Z0-9_]+$")
    account_name: str = Field(..., min_length=2, max_length=150)
    account_type: Literal["asset", "liability", "equity", "revenue", "expense"]
    currency: Currency = Currency.USD
    merchant_id: str | None = Field(default=None, max_length=36)


class LedgerAccountResponse(PayFlowBaseSchema):
    """Chart of accounts ledger account view."""

    id: str
    account_code: str
    account_name: str
    account_type: str
    currency: str
    merchant_id: str | None = None
    balance: Decimal
    version: int
    created_at: datetime


class JournalLineInput(PayFlowBaseSchema):
    """Single debit or credit line within a balanced double-entry journal."""

    account_code: str = Field(..., min_length=3, max_length=48)
    direction: LedgerDirection
    amount: Decimal = Field(..., gt=Decimal("0"))
    description: str = Field(default="", max_length=255)

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_amount(cls, value: Any) -> Decimal:
        """Reject floating-point values."""
        if isinstance(value, float):
            raise ValueError("Monetary amount must be provided as Decimal or string.")
        return to_decimal(value)


class JournalPostRequest(PayFlowBaseSchema):
    """Balanced multi-line journal entry batch."""

    currency: Currency = Currency.USD
    reference_type: str = Field(..., min_length=2, max_length=40)
    reference_id: str = Field(..., min_length=2, max_length=64)
    lines: list[JournalLineInput] = Field(..., min_length=2)


class LedgerEntryResponse(PayFlowBaseSchema):
    """Immutable double-entry ledger line."""

    id: str
    entry_reference: str
    journal_batch_id: str
    account_id: str
    direction: str
    amount: Decimal
    currency: str
    reference_type: str
    reference_id: str
    description: str
    created_at: datetime


class TrialBalanceLine(PayFlowBaseSchema):
    """Per-account debit/credit summary line in a trial balance."""

    account_code: str
    account_name: str
    account_type: str
    currency: str
    total_debits: Decimal
    total_credits: Decimal
    net_balance: Decimal


class TrialBalanceResponse(PayFlowBaseSchema):
    """Double-entry trial balance proving debits equal credits."""

    currency: str
    total_debits: Decimal
    total_credits: Decimal
    is_balanced: bool
    accounts: list[TrialBalanceLine]


class StatementAccountLineSchema(PayFlowBaseSchema):
    """Single account balance line in Balance Sheet or Income Statement."""

    account_code: str
    account_name: str
    account_type: str
    balance: Decimal


class IncomeStatementResponse(PayFlowBaseSchema):
    """Profit and loss summary derived from revenue and expense ledger accounts."""

    currency: Currency
    generated_at: datetime
    total_revenue: Decimal
    total_expenses: Decimal
    net_income: Decimal
    revenue_lines: list[StatementAccountLineSchema]
    expense_lines: list[StatementAccountLineSchema]


class BalanceSheetResponse(PayFlowBaseSchema):
    """Double-entry Balance Sheet proving Assets == Liabilities + Equity + Net Income."""

    currency: Currency
    generated_at: datetime
    total_assets: Decimal
    total_liabilities: Decimal
    total_equity_including_income: Decimal
    is_balanced: bool
    asset_lines: list[StatementAccountLineSchema]
    liability_lines: list[StatementAccountLineSchema]
    equity_lines: list[StatementAccountLineSchema]


class InvariantCheckResponse(PayFlowBaseSchema):
    """Full accounting and wallet invariant check summary."""

    checked_journal_batches: int
    checked_ledger_accounts: int
    checked_wallets: int
    all_passed: bool
    violations: list[str]
