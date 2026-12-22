"""Merchant cohort retention, net dollar retention (NDR), and unit economics calculator."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.money import quantize_amount, to_decimal


@dataclass(frozen=True, slots=True)
class MerchantActivityPoint:
    """Monthly activity record for a single merchant used for cohort retention rollups."""

    merchant_id: str
    cohort_month: str  # YYYY-MM
    activity_month: str  # YYYY-MM
    gross_volume: Decimal
    fee_revenue: Decimal
    gateway_cost: Decimal
    loss_provision: Decimal


@dataclass(frozen=True, slots=True)
class CohortRetentionRow:
    """Retention and net dollar retention metrics for a single cohort pair."""

    cohort_month: str
    activity_month: str
    initial_merchants: int
    retained_merchants: int
    logo_retention_percent: Decimal
    net_dollar_retention_percent: Decimal
    gross_margin_amount: Decimal
    gross_margin_percent: Decimal


@dataclass(frozen=True, slots=True)
class CohortUnitEconomicsSummary:
    """Portfolio-wide unit economics and cohort retention rollup."""

    currency: Currency
    total_cohorts: int
    total_fee_revenue: Decimal
    total_direct_costs: Decimal
    total_gross_margin: Decimal
    portfolio_margin_percent: Decimal
    rows: list[CohortRetentionRow] = field(default_factory=list)


class CohortAnalyticsEngine:
    """Computes SaaS/Fintech cohort logo retention, NDR, and direct contribution margin."""

    @staticmethod
    def build_cohort_report(
        points: list[MerchantActivityPoint],
        *,
        currency: Currency = Currency.USD,
    ) -> CohortUnitEconomicsSummary:
        """Group monthly merchant points by cohort and compute retention & margins."""
        if not points:
            raise ValidationError("Cohort analytics requires at least one activity record.")

        grouped: dict[tuple[str, str], list[MerchantActivityPoint]] = defaultdict(list)
        cohort_base_merchants: dict[str, set[str]] = defaultdict(set)
        cohort_base_revenue: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))

        tot_rev = Decimal("0")
        tot_cost = Decimal("0")

        for pt in points:
            fee = quantize_amount(to_decimal(pt.fee_revenue), currency)
            gw_cost = quantize_amount(to_decimal(pt.gateway_cost), currency)
            loss = quantize_amount(to_decimal(pt.loss_provision), currency)
            grouped[(pt.cohort_month, pt.activity_month)].append(pt)
            if pt.activity_month == pt.cohort_month:
                cohort_base_merchants[pt.cohort_month].add(pt.merchant_id)
                cohort_base_revenue[pt.cohort_month] = quantize_amount(
                    cohort_base_revenue[pt.cohort_month] + fee, currency
                )
            tot_rev = quantize_amount(tot_rev + fee, currency)
            tot_cost = quantize_amount(tot_cost + gw_cost + loss, currency)

        rows: list[CohortRetentionRow] = []
        for cohort_m, act_m in sorted(grouped):
            bucket = grouped[(cohort_m, act_m)]
            active_ids = {p.merchant_id for p in bucket if p.gross_volume > Decimal("0")}
            base_ids = cohort_base_merchants.get(cohort_m, set())
            base_cnt = len(base_ids) if base_ids else len({p.merchant_id for p in bucket})
            base_rev = cohort_base_revenue.get(cohort_m, Decimal("0"))

            bucket_rev = sum(
                (quantize_amount(p.fee_revenue, currency) for p in bucket),
                start=Decimal("0"),
            )
            bucket_cost = sum(
                (quantize_amount(p.gateway_cost + p.loss_provision, currency) for p in bucket),
                start=Decimal("0"),
            )
            margin_amt = quantize_amount(bucket_rev - bucket_cost, currency)

            logo_ret = (
                ((Decimal(len(active_ids)) / Decimal(base_cnt)) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if base_cnt > 0
                else Decimal("0.00")
            )
            ndr = (
                ((bucket_rev / base_rev) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if base_rev > Decimal("0")
                else Decimal("0.00")
            )
            margin_pct = (
                ((margin_amt / bucket_rev) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if bucket_rev > Decimal("0")
                else Decimal("0.00")
            )
            rows.append(
                CohortRetentionRow(
                    cohort_month=cohort_m,
                    activity_month=act_m,
                    initial_merchants=base_cnt,
                    retained_merchants=len(active_ids),
                    logo_retention_percent=logo_ret,
                    net_dollar_retention_percent=ndr,
                    gross_margin_amount=margin_amt,
                    gross_margin_percent=margin_pct,
                )
            )

        tot_margin = quantize_amount(tot_rev - tot_cost, currency)
        port_margin_pct = (
            ((tot_margin / tot_rev) * Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if tot_rev > Decimal("0")
            else Decimal("0.00")
        )
        return CohortUnitEconomicsSummary(
            currency=currency,
            total_cohorts=len({r.cohort_month for r in rows}),
            total_fee_revenue=tot_rev,
            total_direct_costs=tot_cost,
            total_gross_margin=tot_margin,
            portfolio_margin_percent=port_margin_pct,
            rows=rows,
        )
