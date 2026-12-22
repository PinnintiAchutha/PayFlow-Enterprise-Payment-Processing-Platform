"""Developer API plan quota tracker and Decimal-safe overage usage billing calculator."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import RateLimitExceededError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount


class APIPlanTier(StrEnum):
    """Commercial developer API quota tiers."""

    SANDBOX_FREE = "sandbox_free"
    GROWTH = "growth"
    ENTERPRISE = "enterprise"


@dataclass(frozen=True, slots=True)
class QuotaPlanSpec:
    """Monthly included call quota, hard burst ceiling & per-block overage pricing."""

    tier: APIPlanTier
    monthly_included_calls: int
    allow_overage_billing: bool
    hard_cap_calls: int
    overage_price_per_1k_calls: Decimal
    base_monthly_fee: Decimal
    currency: Currency = Currency.USD


DEFAULT_API_PLANS: dict[APIPlanTier, QuotaPlanSpec] = {
    APIPlanTier.SANDBOX_FREE: QuotaPlanSpec(
        tier=APIPlanTier.SANDBOX_FREE,
        monthly_included_calls=10_000,
        allow_overage_billing=False,
        hard_cap_calls=10_000,
        overage_price_per_1k_calls=Decimal("0.00"),
        base_monthly_fee=Decimal("0.00"),
    ),
    APIPlanTier.GROWTH: QuotaPlanSpec(
        tier=APIPlanTier.GROWTH,
        monthly_included_calls=100_000,
        allow_overage_billing=True,
        hard_cap_calls=500_000,
        overage_price_per_1k_calls=Decimal("1.50"),
        base_monthly_fee=Decimal("99.00"),
    ),
    APIPlanTier.ENTERPRISE: QuotaPlanSpec(
        tier=APIPlanTier.ENTERPRISE,
        monthly_included_calls=1_000_000,
        allow_overage_billing=True,
        hard_cap_calls=10_000_000,
        overage_price_per_1k_calls=Decimal("0.75"),
        base_monthly_fee=Decimal("499.00"),
    ),
}


@dataclass(frozen=True, slots=True)
class QuotaBillStatement:
    """Monthly metered developer API billing summary without floating-point math."""

    statement_reference: str
    client_id: str
    plan_tier: APIPlanTier
    total_api_calls: int
    billable_overage_calls: int
    overage_blocks_billed: int
    base_fee: Decimal
    overage_fee: Decimal
    total_due: Decimal
    currency: Currency
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class APIQuotaBillingEngine:
    """Meters monthly API client call volume, enforces hard caps & computes overage bills."""

    def __init__(self, plans: dict[APIPlanTier, QuotaPlanSpec] | None = None) -> None:
        self.plans = dict(plans or DEFAULT_API_PLANS)
        self._usage: dict[tuple[str, str], int] = {}

    def record_calls(
        self,
        *,
        client_id: str,
        billing_month: str,
        tier: APIPlanTier,
        call_count: int = 1,
    ) -> int:
        """Increment monthly metered calls enforcing plan hard caps cleanly."""
        if call_count < 1:
            raise ValidationError("call_count must be positive.")
        spec = self.plans[tier]
        key = (client_id, billing_month)
        current = self._usage.get(key, 0)
        projected = current + call_count
        if projected > spec.hard_cap_calls:
            raise RateLimitExceededError(
                f"API client exceeded monthly plan ceiling ({spec.hard_cap_calls} calls).",
                details={"tier": tier.value, "used": current, "attempted_add": call_count},
            )
        self._usage[key] = projected
        return projected

    def calculate_monthly_bill(
        self,
        *,
        client_id: str,
        billing_month: str,
        tier: APIPlanTier,
        now: datetime | None = None,
    ) -> QuotaBillStatement:
        """Compute base fee + ceiling-rounded 1,000-call overage blocks using Decimal."""
        spec = self.plans[tier]
        total_calls = self._usage.get((client_id, billing_month), 0)
        excess = max(0, total_calls - spec.monthly_included_calls)
        blocks = ((excess + 999) // 1000) if (excess > 0 and spec.allow_overage_billing) else 0
        overage_fee = quantize_amount(
            Decimal(blocks) * spec.overage_price_per_1k_calls,
            spec.currency,
        )
        base = quantize_amount(spec.base_monthly_fee, spec.currency)
        total = quantize_amount(base + overage_fee, spec.currency)
        return QuotaBillStatement(
            statement_reference=generate_reference("qbl"),
            client_id=client_id,
            plan_tier=tier,
            total_api_calls=total_calls,
            billable_overage_calls=excess,
            overage_blocks_billed=blocks,
            base_fee=base,
            overage_fee=overage_fee,
            total_due=total,
            currency=spec.currency,
            generated_at=now or datetime.now(UTC),
        )
