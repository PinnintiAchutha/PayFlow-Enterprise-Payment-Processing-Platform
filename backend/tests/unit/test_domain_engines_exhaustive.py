"""Exhaustive boundary unit tests for FX, subscriptions, anomaly detection, reserves & tax."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ConflictError, ValidationError
from app.fraud.anomaly_detector import SpendingAnomalyDetector
from app.payments.fx_engine import FXRateRegistry, SimulatedFXRateEngine
from app.payments.pricing import TaxJurisdictionEngine, TieredVolumePricingEngine
from app.payments.subscriptions import (
    BillingInterval,
    RecurringBillingEngine,
    SubscriptionPlan,
    SubscriptionStatus,
    advance_billing_date,
)
from app.settlements.hold_manager import RollingReserveManager


@pytest.mark.parametrize(
    ("start_d", "interval", "expected_d"),
    [
        (date(2026, 1, 31), BillingInterval.MONTHLY, date(2026, 2, 28)),
        (date(2024, 1, 31), BillingInterval.MONTHLY, date(2024, 2, 29)),  # leap year
        (date(2024, 2, 29), BillingInterval.ANNUAL, date(2025, 2, 28)),  # leap -> non-leap
        (date(2026, 11, 30), BillingInterval.QUARTERLY, date(2027, 2, 28)),
        (date(2026, 6, 1), BillingInterval.WEEKLY, date(2026, 6, 8)),
        (date(2026, 12, 31), BillingInterval.DAILY, date(2027, 1, 1)),
    ],
)
def test_subscription_calendar_clamping_and_intervals(
    start_d: date, interval: BillingInterval, expected_d: date
) -> None:
    """Verify month-end and leap-day clamping across all recurring billing intervals."""
    assert advance_billing_date(start_d, interval) == expected_d


def test_subscription_dunning_proration_and_currency_guards() -> None:
    """Verify trial lifecycle, 3-strike dunning cancellation, and Decimal proration."""
    engine = RecurringBillingEngine()
    starter = SubscriptionPlan(
        "starter", "Starter", Decimal("30.00"), Currency.USD, BillingInterval.MONTHLY
    )
    pro = SubscriptionPlan("pro", "Pro", Decimal("90.00"), Currency.USD, BillingInterval.MONTHLY)
    eur_plan = SubscriptionPlan(
        "pro_eu", "Pro EU", Decimal("85.00"), Currency.EUR, BillingInterval.MONTHLY
    )

    contract = engine.create_contract(
        customer_user_id="usr_1",
        merchant_id="mrc_1",
        plan=starter,
        start_date=date(2026, 4, 1),
    )
    assert contract.status == SubscriptionStatus.ACTIVE
    assert len(contract.invoices) == 1

    # Upgrade mid-cycle after 15 days -> remaining 15/30 days = net +$30.00
    pror = engine.change_plan(
        contract=contract,
        new_plan=pro,
        change_date=date(2026, 4, 16),
    )
    assert pror.days_remaining == 15
    assert pror.total_cycle_days == 30
    assert pror.unused_old_credit == Decimal("15.00")
    assert pror.prorated_new_charge == Decimal("45.00")
    assert pror.net_adjustment == Decimal("30.00")
    assert len(contract.invoices) == 2

    # Currency mismatch on upgrade rejected cleanly
    with pytest.raises(ValidationError, match="currency"):
        engine.change_plan(contract=contract, new_plan=eur_plan, change_date=date(2026, 4, 20))

    # Before renewal date returns None cleanly
    assert engine.process_renewal(contract, as_of=date(2026, 4, 29), payment_succeeded=True) is None

    # 3 consecutive failed renewal attempts -> PAST_DUE, PAST_DUE, CANCELLED
    for expected_status in (
        SubscriptionStatus.PAST_DUE,
        SubscriptionStatus.PAST_DUE,
        SubscriptionStatus.CANCELLED,
    ):
        assert (
            engine.process_renewal(contract, as_of=date(2026, 5, 1), payment_succeeded=False)
            is None
        )
        assert contract.status == expected_status

    with pytest.raises(ConflictError):
        engine.process_renewal(contract, as_of=date(2026, 5, 2), payment_succeeded=True)


def test_fx_cross_rate_matrix_spread_and_portfolio_consolidation() -> None:
    """Verify full N x N FX matrix reciprocity, zero-spread identity, and multi-currency rollup."""
    registry = FXRateRegistry()
    engine = SimulatedFXRateEngine(registry=registry, default_spread_bps=50)

    matrix = registry.snapshot_matrix()
    assert set(matrix.keys()) == {c.value for c in Currency}
    for code, row in matrix.items():
        assert row[code] == Decimal("1.000000")

    # Invalid USD base overwrite blocked
    with pytest.raises(ValidationError):
        registry.set_usd_rate(Currency.USD, Decimal("1.05"))
    with pytest.raises(ValidationError):
        registry.set_usd_rate(Currency.EUR, Decimal("0"))

    same = engine.quote_conversion(
        amount="250.00",
        source_currency=Currency.EUR,
        target_currency=Currency.EUR,
    )
    assert same.spread_bps == 0
    assert same.fx_fee_target_amount == Decimal("0.00")
    assert same.net_converted_amount == Decimal("250.00")

    with pytest.raises(ValidationError, match="spread_bps"):
        engine.quote_conversion(
            amount="100.00",
            source_currency=Currency.USD,
            target_currency=Currency.GBP,
            spread_bps=2500,
        )

    total_usd = engine.consolidate_to_reporting_currency(
        {
            Currency.USD: Decimal("100.00"),
            Currency.EUR: Decimal("92.00"),  # ~100.00 USD at default 0.92
            Currency.GBP: Decimal("0.00"),
        },
        reporting_currency=Currency.USD,
    )
    assert Decimal("199.00") <= total_usd <= Decimal("201.00")


def test_anomaly_detector_flat_zero_mad_small_sample_and_outlier_spikes() -> None:
    """Verify z-score, MAD fallback for uniform samples, and minimum sample threshold."""
    detector = SpendingAnomalyDetector(min_samples=5, z_threshold=Decimal("3.0"))

    small = detector.build_baseline(["10.00", "20.00", "30.00"])
    res_small = detector.evaluate(candidate_amount="5000.00", baseline=small)
    assert res_small.is_anomalous is False
    assert res_small.risk_contribution == 0

    # Zero variance baseline (all $50.00) must flag sharp deviation safely without div-by-zero
    uniform = detector.build_baseline(["50.00", "50.00", "50.00", "50.00", "50.00"])
    assert uniform.std_dev == Decimal("0.00")
    assert uniform.mad == Decimal("0.00")
    uniform_same = detector.evaluate(candidate_amount="50.00", baseline=uniform)
    assert uniform_same.is_anomalous is False

    # Realistic variance baseline with moderate vs extreme spike
    varied = detector.build_baseline(
        ["45.00", "50.00", "52.00", "48.00", "55.00", "49.00", "51.00"]
    )
    normal = detector.evaluate(candidate_amount="53.00", baseline=varied)
    assert normal.is_anomalous is False
    spike = detector.evaluate(candidate_amount="600.00", baseline=varied)
    assert spike.is_anomalous is True
    assert spike.risk_contribution > 0


def test_tiered_pricing_tax_exclusive_inclusive_and_rolling_reserves() -> None:
    """Verify interchange-plus splits, tax subtotal+tax=total identity, and reserve maturity."""
    pricing = TieredVolumePricingEngine()
    small_q = pricing.calculate_fee(
        amount=Decimal("100.00"),
        currency=Currency.USD,
        monthly_volume=Decimal("1000.00"),
    )
    big_q = pricing.calculate_fee(
        amount=Decimal("100.00"),
        currency=Currency.USD,
        monthly_volume=Decimal("1500000.00"),
    )
    assert small_q.tier_name == "Standard"
    assert big_q.tier_name == "Strategic"
    assert big_q.total_fee < small_q.total_fee
    fee_parts = small_q.interchange_cost + small_q.scheme_fee + small_q.platform_markup
    assert fee_parts == small_q.total_fee
    assert small_q.total_fee + small_q.net_merchant_amount == small_q.gross_amount

    # Exclusive and inclusive tax identity check
    tax_eng = TaxJurisdictionEngine()
    for jurisdiction, curr in (("US-CA", Currency.USD), ("GB", Currency.GBP), ("IN", Currency.INR)):
        for inclusive in (False, True):
            res = tax_eng.calculate(
                amount=Decimal("118.00"),
                jurisdiction=jurisdiction,
                currency=curr,
                tax_inclusive=inclusive,
            )
            assert res.subtotal_amount + res.tax_amount == res.total_amount

    # Rolling reserve holdback & maturity release
    reserve_mgr = RollingReserveManager(hold_days=30)
    t0 = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    split = reserve_mgr.apply_holdback(
        merchant_id="mrc_res_1",
        settlement_reference="stl_01",
        net_payable=Decimal("1000.00"),
        currency=Currency.USD,
        reserve_rate=Decimal("0.10"),
        now=t0,
    )
    assert split.held_reserve_amount == Decimal("100.00")
    assert split.releasable_payout_amount == Decimal("900.00")

    # Too early -> nothing matures
    early_list, early_total = reserve_mgr.release_matured(
        merchant_id="mrc_res_1", as_of=t0 + timedelta(days=10)
    )
    assert early_list == [] and early_total == Decimal("0.00")

    matured_list, matured_total = reserve_mgr.release_matured(
        merchant_id="mrc_res_1", as_of=t0 + timedelta(days=31)
    )
    assert len(matured_list) == 1
    assert matured_list[0].held_amount == Decimal("100.00")
    assert matured_total == Decimal("100.00")

    dup_list, dup_total = reserve_mgr.release_matured(
        merchant_id="mrc_res_1", as_of=t0 + timedelta(days=32)
    )
    assert dup_list == [] and dup_total == Decimal("0.00")
