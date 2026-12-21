"""Statistical z-score and median-deviation transaction amount anomaly detector."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from statistics import median

from app.core.money import to_decimal


@dataclass(frozen=True, slots=True)
class SpendingBaseline:
    """Historical customer or merchant spending profile computed with Decimal precision."""

    sample_size: int
    mean_amount: Decimal
    std_dev: Decimal
    median_amount: Decimal
    mad: Decimal
    p95_estimate: Decimal


@dataclass(frozen=True, slots=True)
class AnomalyResult:
    """Evaluation outcome comparing a candidate payment against historical baseline."""

    is_anomalous: bool
    z_score: Decimal
    modified_z_score: Decimal
    risk_contribution: int
    reason: str


class SpendingAnomalyDetector:
    """Detects abnormal amount spikes relative to historical Decimal payment baselines."""

    def __init__(
        self,
        *,
        min_samples: int = 5,
        z_threshold: Decimal = Decimal("3.0"),
        mad_threshold: Decimal = Decimal("3.5"),
    ) -> None:
        self.min_samples = min_samples
        self.z_threshold = z_threshold
        self.mad_threshold = mad_threshold

    def build_baseline(self, historical_amounts: list[Decimal | int | str]) -> SpendingBaseline:
        """Compute mean, population std-dev, median, MAD, and upper quantile estimate."""
        decimals = sorted(to_decimal(x) for x in historical_amounts if to_decimal(x) > Decimal("0"))
        n = len(decimals)
        if n == 0:
            zero = Decimal("0.00")
            return SpendingBaseline(0, zero, zero, zero, zero, zero)

        total = sum(decimals, start=Decimal("0"))
        mean = (total / Decimal(n)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        variance = sum(((x - mean) ** 2 for x in decimals), start=Decimal("0")) / Decimal(n)
        std_dev = variance.sqrt().quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        med = Decimal(str(median(decimals))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        abs_devs = [abs(x - med) for x in decimals]
        mad = Decimal(str(median(abs_devs))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        p95_idx = min(n - 1, max(0, int((n - 1) * 0.95)))
        p95 = decimals[p95_idx].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        return SpendingBaseline(
            sample_size=n,
            mean_amount=mean,
            std_dev=std_dev,
            median_amount=med,
            mad=mad,
            p95_estimate=p95,
        )

    def evaluate(
        self,
        *,
        candidate_amount: Decimal | int | str,
        baseline: SpendingBaseline,
    ) -> AnomalyResult:
        """Evaluate whether ``candidate_amount`` is a statistical spending outlier."""
        amt = to_decimal(candidate_amount)
        if baseline.sample_size < self.min_samples:
            return AnomalyResult(
                is_anomalous=False,
                z_score=Decimal("0.00"),
                modified_z_score=Decimal("0.00"),
                risk_contribution=0,
                reason="Insufficient history for statistical baseline.",
            )

        if baseline.std_dev > Decimal("0"):
            z_score = ((amt - baseline.mean_amount) / baseline.std_dev).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        else:
            z_score = (
                Decimal("10.00")
                if amt > baseline.mean_amount * Decimal("2")
                else Decimal("0.00")
            )

        if baseline.mad > Decimal("0"):
            mod_z = (
                (Decimal("0.6745") * (amt - baseline.median_amount)) / baseline.mad
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            mod_z = Decimal("0.00")

        triggered_z = z_score >= self.z_threshold
        triggered_mad = mod_z >= self.mad_threshold
        is_anomalous = triggered_z or triggered_mad

        if not is_anomalous:
            return AnomalyResult(
                is_anomalous=False,
                z_score=z_score,
                modified_z_score=mod_z,
                risk_contribution=0,
                reason="Transaction amount aligns with historical spending profile.",
            )

        contribution = 35 if (z_score >= Decimal("5.0") or mod_z >= Decimal("6.0")) else 20
        return AnomalyResult(
            is_anomalous=True,
            z_score=z_score,
            modified_z_score=mod_z,
            risk_contribution=contribution,
            reason=(
                f"Statistical spending spike detected (z={z_score}, modified_z={mod_z}, "
                f"baseline_mean={baseline.mean_amount})."
            ),
        )
