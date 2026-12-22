"""Unit and integration tests for InstallmentPlanEngine and DeveloperSandboxHarness."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.core.constants import Currency
from app.core.exceptions import ConflictError, LimitExceededError, ValidationError
from app.refunds.installments import InstallmentPlanEngine, InstallmentStatus
from app.sdk.sandbox_harness import DeveloperSandboxHarness


def test_installment_plan_penny_conservation_delinquency_and_refund_rebalance() -> None:
    """Verify Split-Pay penny conservation, past-due late fee, and refund rebalancing."""
    eng = InstallmentPlanEngine(cadence_days=14)
    start = date(2026, 12, 1)

    # $100.00 across 3 tranches -> [33.34, 33.33, 33.33]
    plan = eng.create_plan(
        payment_reference="pay_bnpl_01",
        customer_user_id="cust_1",
        merchant_id="merch_1",
        total_amount=Decimal("100.00"),
        currency=Currency.USD,
        installments=3,
        first_due_date=start,
    )
    assert [s.principal_due for s in plan.slices] == [
        Decimal("33.34"),
        Decimal("33.33"),
        Decimal("33.33"),
    ]
    assert plan.remaining_balance == Decimal("100.00")

    # Collect tranche #1
    s1 = eng.pay_next_installment(plan.plan_reference)
    assert s1.status == InstallmentStatus.PAID
    assert plan.remaining_balance == Decimal("66.66")

    # Advance clock past slice #2 due_date -> mark overdue + add $5.00 late fee
    overdue = eng.mark_past_due(plan.plan_reference, as_of=start + timedelta(days=16))
    assert len(overdue) == 1
    assert overdue[0].status == InstallmentStatus.PAST_DUE
    assert overdue[0].late_fee == Decimal("5.00")

    # Partial refund of $50.00 trims final tranches (#3=33.33 -> 0, #2 principal reduces by 16.67)
    cash_back = eng.apply_partial_refund(plan.plan_reference, refund_amount=Decimal("50.00"))
    assert cash_back == Decimal("0.00")
    assert plan.slices[2].status == InstallmentStatus.CANCELLED_REFUNDED
    assert plan.slices[1].principal_due == Decimal("16.66")

    # Settling tranche #2 completes plan
    paid2 = eng.pay_next_installment(plan.plan_reference)
    assert paid2.paid_amount == Decimal("21.66")  # 16.66 principal + 5.00 late fee
    assert plan.remaining_balance == Decimal("0.00")

    with pytest.raises(ConflictError):
        eng.pay_next_installment(plan.plan_reference)
    with pytest.raises(LimitExceededError):
        eng.apply_partial_refund(plan.plan_reference, refund_amount=Decimal("60.00"))
    with pytest.raises(ValidationError):
        eng.create_plan(
            payment_reference="bad",
            customer_user_id="c",
            merchant_id="m",
            total_amount=Decimal("10.00"),
            currency=Currency.USD,
            installments=1,
        )


def test_developer_sandbox_harness_executes_all_offline_probes(client: TestClient) -> None:
    """Confirm DeveloperSandboxHarness validates FastAPI routes, security headers, & HMAC."""
    harness = DeveloperSandboxHarness(client)
    report = harness.run_all_checks()
    assert report.total_checks == 4
    assert report.passed_checks == 4
    assert report.all_passed is True
