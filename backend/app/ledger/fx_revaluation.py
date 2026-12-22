"""Multi-currency treasury FX revaluation calculator and balanced journal builder."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from app.core.constants import Currency, LedgerDirection
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, to_decimal
from app.payments.fx_engine import FXRateRegistry


@dataclass(frozen=True, slots=True)
class CurrencyHoldingPosition:
    """Recorded foreign-currency ledger exposure carried at book exchange cost."""

    currency: Currency
    foreign_amount: Decimal
    historical_usd_cost: Decimal
    account_code: str


@dataclass(frozen=True, slots=True)
class FXRevaluationLine:
    """Per-currency mark-to-market unrealized gain or loss breakdown."""

    currency: Currency
    account_code: str
    foreign_amount: Decimal
    historical_reporting_value: Decimal
    current_reporting_value: Decimal
    unrealized_pnl: Decimal  # positive = gain, negative = loss
    applied_spot_rate: Decimal


@dataclass(frozen=True, slots=True)
class RevaluationJournalLine:
    """Double-entry debit or credit adjustment line produced by revaluation."""

    account_code: str
    direction: LedgerDirection
    amount: Decimal
    currency: Currency
    description: str


@dataclass(frozen=True, slots=True)
class FXRevaluationBatch:
    """Consolidated multi-currency mark-to-market report and balanced journal lines."""

    batch_reference: str
    reporting_currency: Currency
    revalued_at: datetime
    net_unrealized_pnl: Decimal
    lines: list[FXRevaluationLine] = field(default_factory=list)
    journal_lines: list[RevaluationJournalLine] = field(default_factory=list)

    @property
    def is_balanced(self) -> bool:
        """Confirm generated debit and credit revaluation adjustments balance strictly."""
        debits = sum(
            (j.amount for j in self.journal_lines if j.direction == LedgerDirection.DEBIT),
            start=Decimal("0"),
        )
        credits = sum(
            (j.amount for j in self.journal_lines if j.direction == LedgerDirection.CREDIT),
            start=Decimal("0"),
        )
        return debits == credits


class FXRevaluationEngine:
    """Revalues foreign-currency asset/liability positions into balanced GAAP journals."""

    GAIN_LOSS_ACCOUNT_PREFIX = "REV_FX_REVALUATION"

    def __init__(self, registry: FXRateRegistry | None = None) -> None:
        self.registry = registry or FXRateRegistry()

    def revalue_positions(
        self,
        positions: list[CurrencyHoldingPosition],
        *,
        reporting_currency: Currency = Currency.USD,
        now: datetime | None = None,
    ) -> FXRevaluationBatch:
        """Calculate mark-to-market FX variances and generate balanced accounting entries."""
        ts = now or datetime.now(UTC)
        reval_lines: list[FXRevaluationLine] = []
        journal_lines: list[RevaluationJournalLine] = []
        net_pnl = Decimal("0")
        gl_account = f"{self.GAIN_LOSS_ACCOUNT_PREFIX}_{reporting_currency.value}"

        for pos in positions:
            f_amt = quantize_amount(to_decimal(pos.foreign_amount), pos.currency)
            hist_val = quantize_amount(to_decimal(pos.historical_usd_cost), reporting_currency)
            if f_amt < Decimal("0"):
                raise ValidationError(
                    f"Foreign holding balance for {pos.currency.value} cannot be negative."
                )

            spot = self.registry.cross_rate(pos.currency, reporting_currency)
            current_val = (
                f_amt
                if pos.currency == reporting_currency
                else quantize_amount(f_amt * spot, reporting_currency)
            )
            pnl = quantize_amount(current_val - hist_val, reporting_currency)
            net_pnl = quantize_amount(net_pnl + pnl, reporting_currency)

            reval_lines.append(
                FXRevaluationLine(
                    currency=pos.currency,
                    account_code=pos.account_code,
                    foreign_amount=f_amt,
                    historical_reporting_value=hist_val,
                    current_reporting_value=current_val,
                    unrealized_pnl=pnl,
                    applied_spot_rate=spot,
                )
            )

            if pnl > Decimal("0"):
                journal_lines.append(
                    RevaluationJournalLine(
                        account_code=pos.account_code,
                        direction=LedgerDirection.DEBIT,
                        amount=pnl,
                        currency=reporting_currency,
                        description=f"FX mark-to-market gain on {pos.currency.value}",
                    )
                )
                journal_lines.append(
                    RevaluationJournalLine(
                        account_code=gl_account,
                        direction=LedgerDirection.CREDIT,
                        amount=pnl,
                        currency=reporting_currency,
                        description=f"Unrealized FX gain recognized ({pos.currency.value})",
                    )
                )
            elif pnl < Decimal("0"):
                loss_abs = abs(pnl)
                journal_lines.append(
                    RevaluationJournalLine(
                        account_code=gl_account,
                        direction=LedgerDirection.DEBIT,
                        amount=loss_abs,
                        currency=reporting_currency,
                        description=f"Unrealized FX loss recognized ({pos.currency.value})",
                    )
                )
                journal_lines.append(
                    RevaluationJournalLine(
                        account_code=pos.account_code,
                        direction=LedgerDirection.CREDIT,
                        amount=loss_abs,
                        currency=reporting_currency,
                        description=f"FX mark-to-market writedown on {pos.currency.value}",
                    )
                )

        return FXRevaluationBatch(
            batch_reference=generate_reference("fxr"),
            reporting_currency=reporting_currency,
            revalued_at=ts,
            net_unrealized_pnl=net_pnl,
            lines=reval_lines,
            journal_lines=journal_lines,
        )
