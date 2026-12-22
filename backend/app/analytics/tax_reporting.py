"""Simulated 1099-K merchant tax threshold monitoring and backup withholding engine."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, to_decimal


class TaxFilingStatus(StrEnum):
    """Reportability determination under federal/state 1099-K thresholds."""

    BELOW_THRESHOLD = "below_threshold"
    REPORTABLE = "reportable"
    WITHHOLDING_TRIGGERED = "withholding_triggered"


@dataclass(frozen=True, slots=True)
class MerchantTaxProfileInput:
    """Annual gross captured volume, transaction count & TIN verification status."""

    merchant_id: str
    legal_name: str
    country_code: str
    jurisdiction_code: str  # e.g. US-CA, US-TX, US-VT, US-MA
    currency: Currency
    annual_gross_volume: Decimal
    annual_transaction_count: int
    tin_verified: bool
    prior_year_withheld: Decimal = Decimal("0.00")


@dataclass(frozen=True, slots=True)
class Form1099KSummary:
    """Simulated annual 1099-K determination and required backup withholding schedule."""

    filing_reference: str
    tax_year: int
    merchant_id: str
    legal_name: str
    jurisdiction_code: str
    currency: Currency
    gross_reportable_amount: Decimal
    transaction_count: int
    applicable_amount_threshold: Decimal
    applicable_tx_threshold: int
    tin_verified: bool
    filing_status: TaxFilingStatus
    backup_withholding_rate: Decimal
    required_withholding_amount: Decimal
    net_after_withholding: Decimal
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class TaxWithholding1099KEngine:
    """Evaluates merchant 1099-K filing obligations & backup withholding reserves."""

    DEFAULT_FEDERAL_AMOUNT_THRESHOLD = Decimal("20000.00")
    DEFAULT_FEDERAL_TX_COUNT = 200
    BACKUP_WITHHOLDING_RATE = Decimal("0.2400")  # 24% statutory backup rate

    # Certain US states impose lower $600 / 1-tx thresholds cleanly
    STATE_LOWER_THRESHOLDS: dict[str, tuple[Decimal, int]] = {
        "US-MA": (Decimal("600.00"), 1),
        "US-VT": (Decimal("600.00"), 1),
        "US-VA": (Decimal("600.00"), 1),
        "US-MD": (Decimal("600.00"), 1),
        "US-CA": (Decimal("600.00"), 1),
    }

    @classmethod
    def resolve_thresholds(cls, jurisdiction_code: str) -> tuple[Decimal, int]:
        """Return ``(amount_threshold, tx_count_threshold)`` for a jurisdiction."""
        code = jurisdiction_code.strip().upper()
        if code in cls.STATE_LOWER_THRESHOLDS:
            return cls.STATE_LOWER_THRESHOLDS[code]
        return (cls.DEFAULT_FEDERAL_AMOUNT_THRESHOLD, cls.DEFAULT_FEDERAL_TX_COUNT)

    @classmethod
    def evaluate_merchant_filing(
        cls,
        profile: MerchantTaxProfileInput,
        *,
        tax_year: int = 2026,
        now: datetime | None = None,
    ) -> Form1099KSummary:
        """Determine 1099-K reportability & backup withholding obligations for one merchant."""
        if tax_year < 2020 or tax_year > 2099:
            raise ValidationError("Invalid tax_year specified.")
        if profile.annual_transaction_count < 0:
            raise ValidationError("annual_transaction_count cannot be negative.")

        gross = quantize_amount(to_decimal(profile.annual_gross_volume), profile.currency)
        if gross < Decimal("0"):
            raise ValidationError("annual_gross_volume cannot be negative.")

        prior_wh = quantize_amount(to_decimal(profile.prior_year_withheld), profile.currency)
        amt_thresh, tx_thresh = cls.resolve_thresholds(profile.jurisdiction_code)

        crosses_federal_dual = (
            gross >= amt_thresh and profile.annual_transaction_count >= tx_thresh
        )
        # Single lower-threshold states report when tx_thresh == 1 and gross >= amt_thresh
        crosses_state = (
            tx_thresh == 1 and gross >= amt_thresh and profile.annual_transaction_count >= 1
        )
        is_reportable = crosses_federal_dual or crosses_state

        if not is_reportable:
            status = TaxFilingStatus.BELOW_THRESHOLD
            withholding_needed = quantize_amount(Decimal("0"), profile.currency)
        elif not profile.tin_verified:
            status = TaxFilingStatus.WITHHOLDING_TRIGGERED
            target_wh = quantize_amount(gross * cls.BACKUP_WITHHOLDING_RATE, profile.currency)
            withholding_needed = quantize_amount(
                max(Decimal("0"), target_wh - prior_wh), profile.currency
            )
        else:
            status = TaxFilingStatus.REPORTABLE
            withholding_needed = quantize_amount(Decimal("0"), profile.currency)

        net_after = quantize_amount(gross - withholding_needed, profile.currency)
        return Form1099KSummary(
            filing_reference=generate_reference("tax"),
            tax_year=tax_year,
            merchant_id=profile.merchant_id,
            legal_name=profile.legal_name,
            jurisdiction_code=profile.jurisdiction_code.strip().upper(),
            currency=profile.currency,
            gross_reportable_amount=gross,
            transaction_count=profile.annual_transaction_count,
            applicable_amount_threshold=amt_thresh,
            applicable_tx_threshold=tx_thresh,
            tin_verified=profile.tin_verified,
            filing_status=status,
            backup_withholding_rate=(
                cls.BACKUP_WITHHOLDING_RATE
                if not profile.tin_verified and is_reportable
                else Decimal("0.0000")
            ),
            required_withholding_amount=withholding_needed,
            net_after_withholding=net_after,
            generated_at=now or datetime.now(UTC),
        )
