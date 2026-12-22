"""Unit tests for RecurringBillingEngine, month-end calendar math, proration, and dunning."""

from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ConflictError, ValidationError
from app.payments.subscriptions import (
    BillingInterval,
    RecurringBillingEngine,
    SubscriptionPlan,
    SubscriptionStatus,
    advance_billing_date,
)


def test_advance_billing_date_handles_month_end_and_leap_years() -> None:
    assert advance_billing_date(date(2024, 1, 31), BillingInterval.MONTHLY) == date(2024, 2, 29)
    assert advance_billing_date(date(2025, 1, 31), BillingInterval.MONTHLY) == date(2025, 2, 28)
    assert advance_billing_date(date(2026, 3, 15), BillingInterval.QUARTERLY) == date(2026, 6, 15)
    assert advance_billing_date(date(2024, 2, 29), BillingInterval.ANNUAL) == date(2025, 2, 28)


def test_subscription_trial_renewal_proration_and_dunning() -> None:
    engine = RecurringBillingEngine()
    starter = SubscriptionPlan(
        plan_code="starter",
        name="Starter Monthly",
        amount=Decimal("30.00"),
        currency=Currency.USD,
        interval=BillingInterval.MONTHLY,
        trial_days=14,
    )
    pro = SubscriptionPlan(
        plan_code="pro",
        name="Pro Monthly",
        amount=Decimal("90.00"),
        currency=Currency.USD,
        interval=BillingInterval.MONTHLY,
    )

    contract = engine.create_contract(
        customer_user_id="usr_1",
        merchant_id="mrc_1",
        plan=starter,
        start_date=date(2026, 6, 1),
    )
    assert contract.status == SubscriptionStatus.TRIALING
    assert len(contract.invoices) == 0

    # Too early -> no renewal invoice
    assert engine.process_renewal(contract, as_of=date(2026, 6, 10)) is None

    # Trial ends 2026-06-15 -> activates and bills first cycle to 2026-07-15 (30 days)
    inv = engine.process_renewal(contract, as_of=date(2026, 6, 15), payment_succeeded=True)
    assert inv is not None
    assert contract.status == SubscriptionStatus.ACTIVE
    assert inv.amount == Decimal("30.00")

    # Mid-cycle upgrade halfway through 30-day cycle (2026-06-30 -> 15 days remaining)
    proration = engine.change_plan(
        contract=contract,
        new_plan=pro,
        change_date=date(2026, 6, 30),
    )
    assert proration.unused_old_credit == Decimal("15.00")
    assert proration.prorated_new_charge == Decimal("45.00")
    assert proration.net_adjustment == Decimal("30.00")
    assert len(contract.invoices) == 2

    # Currency mismatch blocked
    eur_plan = SubscriptionPlan(
        plan_code="pro_eur",
        name="Pro EUR",
        amount=Decimal("80.00"),
        currency=Currency.EUR,
        interval=BillingInterval.MONTHLY,
    )
    with pytest.raises(ValidationError):
        engine.change_plan(contract=contract, new_plan=eur_plan, change_date=date(2026, 7, 1))

    # Three consecutive payment failures cancel contract automatically
    engine.process_renewal(contract, as_of=date(2026, 7, 15), payment_succeeded=False)
    assert contract.status == SubscriptionStatus.PAST_DUE
    engine.process_renewal(contract, as_of=date(2026, 7, 16), payment_succeeded=False)
    engine.process_renewal(contract, as_of=date(2026, 7, 17), payment_succeeded=False)
    assert contract.status == SubscriptionStatus.CANCELLED

    with pytest.raises(ConflictError):
        engine.process_renewal(contract, as_of=date(2026, 7, 18), payment_succeeded=True)
