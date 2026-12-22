"""Settlement receivable aging buckets, DSO computation, and reserve release projections."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount

AGING_BUCKET_NAMES: tuple[str, ...] = ("0_7d", "8_30d", "31_60d", "61_90d", "90_plus_d")


@dataclass(frozen=True, slots=True)
class UnsettledReceivableItem:
    """Single unsettled merchant payable or reserve hold with capture timestamp."""

    reference_id: str
    merchant_id: str
    currency: Currency
    amount: Decimal
    captured_date: date
    expected_release_date: date | None = None
    is_disputed: bool = False


@dataclass(frozen=True, slots=True)
class AgingBucketSummary:
    """Totals for one receivable aging interval."""

    bucket: str
    item_count: int
    total_amount: Decimal
    disputed_amount: Decimal
    share_percent: Decimal


@dataclass(frozen=True, slots=True)
class SettlementAgingReport:
    """Merchant or platform-wide receivable aging and DSO telemetry report."""

    report_reference: str
    as_of_date: date
    currency: Currency
    total_open_items: int
    total_open_exposure: Decimal
    overdue_exposure: Decimal
    disputed_exposure: Decimal
    weighted_avg_age_days: Decimal
    buckets: list[AgingBucketSummary] = field(default_factory=list)
    overdue_references: list[str] = field(default_factory=list)
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


def classify_aging_bucket(age_days: int) -> str:
    """Map age in days since capture into standard AR/AP aging bucket."""
    if age_days <= 7:
        return "0_7d"
    if age_days <= 30:
        return "8_30d"
    if age_days <= 60:
        return "31_60d"
    if age_days <= 90:
        return "61_90d"
    return "90_plus_d"


class SettlementAgingEngine:
    """Computes Decimal-safe settlement aging schedules and weighted DSO exposure."""

    @staticmethod
    def analyze_receivables(
        items: list[UnsettledReceivableItem],
        *,
        currency: Currency = Currency.USD,
        as_of: date | None = None,
        sla_cutoff_days: int = 3,
    ) -> SettlementAgingReport:
        """Bucket unsettled items by age, identify overdue obligations, and compute weighted age."""
        if sla_cutoff_days < 0:
            raise ValidationError("sla_cutoff_days cannot be negative.")
        ref_date = as_of or date.today()

        bucket_totals: dict[str, Decimal] = {b: Decimal("0") for b in AGING_BUCKET_NAMES}
        bucket_disputed: dict[str, Decimal] = {b: Decimal("0") for b in AGING_BUCKET_NAMES}
        bucket_counts: dict[str, int] = {b: 0 for b in AGING_BUCKET_NAMES}

        total_exposure = Decimal("0")
        overdue_exposure = Decimal("0")
        disputed_exposure = Decimal("0")
        weighted_days_sum = Decimal("0")
        overdue_refs: list[str] = []

        relevant = [it for it in items if it.currency == currency]
        for it in relevant:
            amt = validate_positive_amount(it.amount, currency=currency)
            if it.captured_date > ref_date:
                raise ValidationError(
                    f"Receivable '{it.reference_id}' captured_date exceeds as_of date."
                )
            age_days = (ref_date - it.captured_date).days
            bucket = classify_aging_bucket(age_days)

            bucket_totals[bucket] = quantize_amount(bucket_totals[bucket] + amt, currency)
            bucket_counts[bucket] += 1
            total_exposure = quantize_amount(total_exposure + amt, currency)
            weighted_days_sum += amt * Decimal(age_days)

            if it.is_disputed:
                bucket_disputed[bucket] = quantize_amount(bucket_disputed[bucket] + amt, currency)
                disputed_exposure = quantize_amount(disputed_exposure + amt, currency)

            is_overdue = (
                it.expected_release_date < ref_date
                if it.expected_release_date is not None
                else age_days > sla_cutoff_days
            )
            if is_overdue:
                overdue_exposure = quantize_amount(overdue_exposure + amt, currency)
                overdue_refs.append(it.reference_id)

        weighted_avg_age = (
            (weighted_days_sum / total_exposure).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if total_exposure > Decimal("0")
            else Decimal("0.00")
        )

        summaries: list[AgingBucketSummary] = []
        for bucket in AGING_BUCKET_NAMES:
            b_amt = bucket_totals[bucket]
            share = (
                ((b_amt * Decimal("100")) / total_exposure).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if total_exposure > Decimal("0")
                else Decimal("0.00")
            )
            summaries.append(
                AgingBucketSummary(
                    bucket=bucket,
                    item_count=bucket_counts[bucket],
                    total_amount=b_amt,
                    disputed_amount=bucket_disputed[bucket],
                    share_percent=share,
                )
            )

        return SettlementAgingReport(
            report_reference=generate_reference("agr"),
            as_of_date=ref_date,
            currency=currency,
            total_open_items=len(relevant),
            total_open_exposure=total_exposure,
            overdue_exposure=overdue_exposure,
            disputed_exposure=disputed_exposure,
            weighted_avg_age_days=weighted_avg_age,
            buckets=summaries,
            overdue_references=sorted(overdue_refs),
        )
