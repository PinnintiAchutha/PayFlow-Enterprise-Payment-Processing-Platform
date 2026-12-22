"""Card-network chargeback monitoring program tracker and reason-code taxonomy."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount


class MonitoringTier(StrEnum):
    """Simulated card-network chargeback monitoring program tiers."""

    HEALTHY = "healthy"
    EARLY_WARNING = "early_warning"
    STANDARD_PROGRAM = "standard_program"
    EXCESSIVE_PROGRAM = "excessive_program"


REASON_CODE_TAXONOMY: dict[str, tuple[str, str]] = {
    "10.4": ("visa", "Other Fraud - Card-Absent Environment"),
    "10.5": ("visa", "Visa Fraud Monitoring Program"),
    "13.1": ("visa", "Merchandise/Services Not Received"),
    "13.3": ("visa", "Not as Described or Defective Merchandise"),
    "4837": ("mastercard", "No Cardholder Authorization"),
    "4853": ("mastercard", "Cardholder Dispute"),
    "4863": ("mastercard", "Cardholder Does Not Recognize Transaction"),
    "4834": ("mastercard", "Point-of-Interaction Error"),
}


@dataclass(frozen=True, slots=True)
class ChargebackEventSample:
    """Single chargeback or dispute record fed into monthly network threshold checks."""

    dispute_reference: str
    merchant_id: str
    reason_code: str
    amount: Decimal
    currency: Currency
    is_fraud_coded: bool = False


@dataclass(frozen=True, slots=True)
class ReasonCodeBreakdown:
    """Aggregated count and volume per card-scheme reason code."""

    reason_code: str
    network: str
    description: str
    dispute_count: int
    total_amount: Decimal


@dataclass(frozen=True, slots=True)
class ChargebackMonitoringReport:
    """Monthly merchant card-scheme chargeback ratio & fee exposure assessment."""

    report_reference: str
    merchant_id: str
    currency: Currency
    total_sales_count: int
    total_sales_volume: Decimal
    dispute_count: int
    dispute_volume: Decimal
    dispute_count_bps: Decimal
    dispute_volume_bps: Decimal
    fraud_share_percent: Decimal
    monitoring_tier: MonitoringTier
    estimated_network_fee_penalty: Decimal
    recommended_actions: list[str] = field(default_factory=list)
    reason_breakdown: list[ReasonCodeBreakdown] = field(default_factory=list)
    evaluated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class ChargebackMonitoringEngine:
    """Evaluates merchant dispute ratios (in bps) against Visa/Mastercard program bands."""

    WARNING_BPS = Decimal("65.00")
    STANDARD_BPS = Decimal("90.00")
    EXCESSIVE_BPS = Decimal("150.00")

    @classmethod
    def evaluate_merchant_month(
        cls,
        *,
        merchant_id: str,
        total_sales_count: int,
        total_sales_volume: Decimal | str,
        disputes: list[ChargebackEventSample],
        currency: Currency = Currency.USD,
    ) -> ChargebackMonitoringReport:
        """Compute dispute rate bps, classify monitoring tier, and summarize reason codes."""
        if total_sales_count < 0:
            raise ValidationError("total_sales_count cannot be negative.")
        sales_vol = quantize_amount(total_sales_volume, currency)
        if sales_vol < Decimal("0"):
            raise ValidationError("total_sales_volume cannot be negative.")

        same_curr = [d for d in disputes if d.currency == currency]
        dispute_vol = Decimal("0")
        fraud_count = 0
        code_counts: Counter[str] = Counter()
        code_vols: dict[str, Decimal] = {}

        for d in same_curr:
            amt = validate_positive_amount(d.amount, currency=currency)
            dispute_vol = quantize_amount(dispute_vol + amt, currency)
            code = d.reason_code.strip()
            code_counts[code] += 1
            code_vols[code] = quantize_amount(code_vols.get(code, Decimal("0")) + amt, currency)
            if d.is_fraud_coded or code in {"10.4", "10.5", "4837"}:
                fraud_count += 1

        disp_count = len(same_curr)
        count_bps = (
            ((Decimal(disp_count) * Decimal("10000")) / Decimal(total_sales_count)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if total_sales_count > 0
            else Decimal("0.00")
        )
        vol_bps = (
            ((dispute_vol * Decimal("10000")) / sales_vol).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if sales_vol > Decimal("0")
            else Decimal("0.00")
        )
        fraud_share = (
            ((Decimal(fraud_count) * Decimal("100")) / Decimal(disp_count)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if disp_count > 0
            else Decimal("0.00")
        )

        # Tier determination follows simulated Visa/Mastercard dispute threshold triggers
        peak_bps = max(count_bps, vol_bps)
        actions: list[str] = []
        penalty = quantize_amount(Decimal("0"), currency)

        if disp_count >= 50 and peak_bps >= cls.EXCESSIVE_BPS:
            tier = MonitoringTier.EXCESSIVE_PROGRAM
            penalty = quantize_amount(Decimal(disp_count) * Decimal("100.00"), currency)
            actions.extend(
                [
                    "Enforce mandatory 3DS2 challenge on all card-absent transactions",
                    "Increase merchant rolling reserve to 15% immediately",
                    "Suspend instant settlement payouts pending risk review",
                ]
            )
        elif disp_count >= 25 and peak_bps >= cls.STANDARD_BPS:
            tier = MonitoringTier.STANDARD_PROGRAM
            penalty = quantize_amount(Decimal(disp_count) * Decimal("50.00"), currency)
            actions.extend(
                [
                    "Enable velocity & AVS/CVV strict matching rules",
                    "Schedule merchant compliance remediation call",
                ]
            )
        elif disp_count >= 10 and peak_bps >= cls.WARNING_BPS:
            tier = MonitoringTier.EARLY_WARNING
            actions.append("Monitor top reason codes and deploy pre-dispute alerts")
        else:
            tier = MonitoringTier.HEALTHY
            actions.append("Maintain standard settlement cadence and automated monitoring")

        breakdown: list[ReasonCodeBreakdown] = []
        for code, count in code_counts.most_common():
            net, desc = REASON_CODE_TAXONOMY.get(code, ("other", "Unclassified Network Code"))
            breakdown.append(
                ReasonCodeBreakdown(
                    reason_code=code,
                    network=net,
                    description=desc,
                    dispute_count=count,
                    total_amount=code_vols[code],
                )
            )

        return ChargebackMonitoringReport(
            report_reference=generate_reference("cbm"),
            merchant_id=merchant_id,
            currency=currency,
            total_sales_count=total_sales_count,
            total_sales_volume=sales_vol,
            dispute_count=disp_count,
            dispute_volume=dispute_vol,
            dispute_count_bps=count_bps,
            dispute_volume_bps=vol_bps,
            fraud_share_percent=fraud_share,
            monitoring_tier=tier,
            estimated_network_fee_penalty=penalty,
            recommended_actions=actions,
            reason_breakdown=breakdown,
        )
