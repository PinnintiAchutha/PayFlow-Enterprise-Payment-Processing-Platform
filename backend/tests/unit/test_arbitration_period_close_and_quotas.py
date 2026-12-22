"""Unit tests for ArbitrationWorkflow, AccountingPeriodClose, and APIQuotaBilling."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ConflictError, RateLimitExceededError, ValidationError
from app.fraud.arbitration import ArbitrationStage, ArbitrationWorkflowEngine
from app.fraud.disputes import DisputeCaseManager, DisputeReasonCode
from app.ledger.period_close import AccountingPeriodCloseEngine, PeriodStatus
from app.security.quota_billing import APIPlanTier, APIQuotaBillingEngine


def test_arbitration_escalation_win_and_concede_paths() -> None:
    """Verify LOST dispute -> pre-arb concede ($0 fee) vs network ruling issuer win ($500 fee)."""
    dsp_mgr = DisputeCaseManager()
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    c1 = dsp_mgr.open_dispute(
        payment_reference="pay_arb_1",
        merchant_id="mrc_1",
        customer_user_id="usr_1",
        captured_amount=Decimal("800.00"),
        disputed_amount=Decimal("800.00"),
        currency=Currency.USD,
        reason_code=DisputeReasonCode.PRODUCT_NOT_RECEIVED,
        now=t0,
    )
    dsp_mgr.resolve_dispute(
        dispute_reference=c1.dispute_reference,
        outcome=c1.status.LOST,
        notes="Insufficient delivery evidence initially",
        now=t0 + timedelta(days=2),
    )

    arb = ArbitrationWorkflowEngine(pre_arb_window_days=10)
    ac1 = arb.initiate_pre_arbitration(
        c1,
        challenger_statement="Signed executive freight receipt newly obtained.",
        now=t0 + timedelta(days=3),
    )
    arb.escalate_to_network(
        ac1.arbitration_reference,
        supplemental_brief="Customs clearance & carrier affidavit enclosed.",
        now=t0 + timedelta(days=4),
    )
    ruled = arb.record_network_ruling(
        ac1.arbitration_reference,
        merchant_prevailed=False,
        ruling_notes="Network upheld issuer evidentiary claim.",
        now=t0 + timedelta(days=12),
    )
    assert ruled.stage == ArbitrationStage.NETWORK_RULED_ISSUER_WIN
    assert ruled.fee_charged_to_merchant == Decimal("500.00")

    # Conceding pre-arb avoids $500 filing fee cleanly
    c2 = dsp_mgr.open_dispute(
        payment_reference="pay_arb_2",
        merchant_id="mrc_1",
        customer_user_id="usr_2",
        captured_amount=Decimal("100.00"),
        disputed_amount=Decimal("100.00"),
        currency=Currency.USD,
        reason_code=DisputeReasonCode.DUPLICATE_PROCESSING,
        now=t0,
    )
    dsp_mgr.resolve_dispute(
        dispute_reference=c2.dispute_reference,
        outcome=c2.status.LOST,
        notes="Confirmed accidental double-post",
    )
    ac2 = arb.initiate_pre_arbitration(c2, challenger_statement="Pending finance review.")
    conceded = arb.accept_liability(ac2.arbitration_reference, notes="Merchant accepts liability.")
    assert conceded.stage == ArbitrationStage.MERCHANT_ACCEPTED
    assert conceded.fee_charged_to_merchant == Decimal("0.00")


def test_accounting_period_close_locks_and_checklist_enforcement() -> None:
    """Block SOFT_CLOSED/HARD_LOCKED close on incomplete tasks & guard backdated postings."""
    eng = AccountingPeriodCloseEngine()
    p = eng.open_period(
        period_code="2026-11",
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 30),
    )
    assert p.status == PeriodStatus.OPEN

    with pytest.raises(ConflictError, match="checklist"):
        eng.transition_status(
            "2026-11", target_status=PeriodStatus.SOFT_CLOSED, actor_id="fin_admin"
        )

    for task in eng.REQUIRED_CLOSE_TASKS:
        eng.mark_task_complete("2026-11", task)

    eng.transition_status("2026-11", target_status=PeriodStatus.SOFT_CLOSED, actor_id="fin_admin")
    # Operational posting blocked, closing adjustment permitted
    with pytest.raises(ConflictError, match="SOFT_CLOSED"):
        eng.assert_posting_date_allowed(date(2026, 11, 18), is_closing_adjustment=False)
    eng.assert_posting_date_allowed(date(2026, 11, 30), is_closing_adjustment=True)

    # Hard lock seals period permanently
    locked = eng.transition_status(
        "2026-11",
        target_status=PeriodStatus.HARD_LOCKED,
        actor_id="controller",
        trial_balance_digest="sha256_tb_clean",
    )
    assert locked.certification_hash is not None
    with pytest.raises(ConflictError, match="HARD_LOCKED"):
        eng.assert_posting_date_allowed(date(2026, 11, 30), is_closing_adjustment=True)


def test_api_quota_metering_overage_billing_and_hard_caps() -> None:
    """Verify sandbox hard cap 429 vs growth tier metered 1,000-call overage Decimal billing."""
    billing = APIQuotaBillingEngine()

    billing.record_calls(
        client_id="cli_free",
        billing_month="2026-12",
        tier=APIPlanTier.SANDBOX_FREE,
        call_count=10_000,
    )
    with pytest.raises(RateLimitExceededError):
        billing.record_calls(
            client_id="cli_free",
            billing_month="2026-12",
            tier=APIPlanTier.SANDBOX_FREE,
            call_count=1,
        )

    # Growth tier: 100,000 included + 2,350 overage -> 3 blocks x $1.50 = $4.50 + $99 = $103.50
    billing.record_calls(
        client_id="cli_growth", billing_month="2026-12", tier=APIPlanTier.GROWTH, call_count=102_350
    )
    stmt = billing.calculate_monthly_bill(
        client_id="cli_growth", billing_month="2026-12", tier=APIPlanTier.GROWTH
    )
    assert stmt.overage_blocks_billed == 3
    assert stmt.overage_fee == Decimal("4.50")
    assert stmt.total_due == Decimal("103.50")

    with pytest.raises(ValidationError):
        billing.record_calls(
            client_id="cli_growth", billing_month="2026-12", tier=APIPlanTier.GROWTH, call_count=0
        )
