"""Configurable reconciliation tolerance policies and automated discrepancy classification."""

from dataclasses import dataclass
from decimal import Decimal

from app.core.constants import Currency, ReconciliationStatus
from app.core.money import quantize_amount
from app.reconciliation.engine import ReconciliationMatchResult


@dataclass(frozen=True, slots=True)
class ReconciliationTolerancePolicy:
    """Configurable minor-unit and percentage tolerances for processor rounding variances."""

    max_minor_variance: Decimal = Decimal("0.05")
    max_bps_variance: int = 10
    auto_resolve_within_tolerance: bool = True


@dataclass(frozen=True, slots=True)
class EvaluatedDiscrepancy:
    """Classification and auto-resolution guidance for a reconciliation comparison row."""

    result: ReconciliationMatchResult
    within_tolerance: bool
    variance_amount: Decimal
    recommended_resolution: str | None = None


class ReconciliationToleranceEngine:
    """Evaluates whether small rounding differences qualify for automated resolution."""

    def __init__(self, policy: ReconciliationTolerancePolicy | None = None) -> None:
        self.policy = policy or ReconciliationTolerancePolicy()

    def classify(
        self,
        result: ReconciliationMatchResult,
        *,
        currency: Currency = Currency.USD,
    ) -> EvaluatedDiscrepancy:
        """Evaluate variance against minor-unit and basis-point tolerance thresholds."""
        if result.status == ReconciliationStatus.MATCHED:
            return EvaluatedDiscrepancy(
                result=result,
                within_tolerance=True,
                variance_amount=quantize_amount(Decimal("0"), currency),
            )

        if result.discrepancy_type != "amount_mismatch":
            return EvaluatedDiscrepancy(
                result=result,
                within_tolerance=False,
                variance_amount=quantize_amount(Decimal("0"), currency),
            )

        internal_amt = result.internal_amount or Decimal("0")
        gateway_amt = result.gateway_amount or Decimal("0")
        diff = quantize_amount(abs(internal_amt - gateway_amt), currency)

        within_minor = diff <= self.policy.max_minor_variance
        max_bps_amt = quantize_amount(
            internal_amt * (Decimal(self.policy.max_bps_variance) / Decimal("10000")),
            currency,
        )
        within_bps = diff <= max_bps_amt
        qualified = within_minor or within_bps

        note = (
            f"Auto-matched within rounding tolerance (variance={diff} {currency.value})."
            if qualified and self.policy.auto_resolve_within_tolerance
            else None
        )
        return EvaluatedDiscrepancy(
            result=result,
            within_tolerance=qualified,
            variance_amount=diff,
            recommended_resolution=note,
        )
