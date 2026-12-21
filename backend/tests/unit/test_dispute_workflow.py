"""Unit tests for DisputeCaseManager chargeback lifecycle and monitoring ratio."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ConflictError, LimitExceededError
from app.fraud.disputes import DisputeCaseManager, DisputeReasonCode, DisputeStatus


def test_dispute_representment_won_and_fee_waiver() -> None:
    mgr = DisputeCaseManager(response_window_days=14)
    t0 = datetime(2026, 6, 1, tzinfo=UTC)

    case = mgr.open_dispute(
        payment_reference="pay_dsp_1",
        merchant_id="mrc_1",
        customer_user_id="usr_1",
        captured_amount=Decimal("250.00"),
        disputed_amount=Decimal("250.00"),
        currency=Currency.USD,
        reason_code=DisputeReasonCode.PRODUCT_NOT_RECEIVED,
        now=t0,
    )
    assert case.status == DisputeStatus.NEEDS_RESPONSE
    assert case.dispute_fee == Decimal("15.00")

    # Cumulative disputed cap prevented
    with pytest.raises(LimitExceededError):
        mgr.open_dispute(
            payment_reference="pay_dsp_1",
            merchant_id="mrc_1",
            customer_user_id="usr_1",
            captured_amount=Decimal("250.00"),
            disputed_amount=Decimal("1.00"),
            currency=Currency.USD,
            reason_code=DisputeReasonCode.PRODUCT_NOT_RECEIVED,
            now=t0,
        )

    mgr.submit_evidence(
        dispute_reference=case.dispute_reference,
        evidence_type="delivery_proof",
        summary="Signed courier delivery receipt matching billing ZIP.",
        submitted_by="merch_owner_1",
        now=t0 + timedelta(days=3),
    )
    won = mgr.resolve_dispute(
        dispute_reference=case.dispute_reference,
        outcome=DisputeStatus.WON,
        notes="Courier signature confirmed receipt.",
        now=t0 + timedelta(days=7),
    )
    assert won.status == DisputeStatus.WON
    assert won.dispute_fee == Decimal("0.00")


def test_dispute_expiry_and_merchant_ratio_monitoring() -> None:
    mgr = DisputeCaseManager(response_window_days=7)
    t0 = datetime(2026, 6, 1, tzinfo=UTC)

    c1 = mgr.open_dispute(
        payment_reference="pay_1",
        merchant_id="mrc_risk",
        customer_user_id="usr_1",
        captured_amount=Decimal("100.00"),
        disputed_amount=Decimal("100.00"),
        currency=Currency.USD,
        reason_code=DisputeReasonCode.FRAUDULENT_ACTIVITY,
        now=t0,
    )
    with pytest.raises(ConflictError):
        mgr.submit_evidence(
            dispute_reference=c1.dispute_reference,
            evidence_type="invoice",
            summary="Late evidence",
            submitted_by="mrc_risk",
            now=t0 + timedelta(days=10),
        )
    assert c1.status == DisputeStatus.EXPIRED

    c2 = mgr.open_dispute(
        payment_reference="pay_2",
        merchant_id="mrc_risk",
        customer_user_id="usr_2",
        captured_amount=Decimal("50.00"),
        disputed_amount=Decimal("50.00"),
        currency=Currency.USD,
        reason_code=DisputeReasonCode.NOT_AS_DESCRIBED,
        now=t0,
    )
    mgr.resolve_dispute(
        dispute_reference=c2.dispute_reference,
        outcome=DisputeStatus.LOST,
        notes="Merchant accepted return claim.",
        now=t0 + timedelta(days=2),
    )

    ratio = mgr.compute_merchant_ratio(merchant_id="mrc_risk", total_captured_payments=100)
    assert ratio.dispute_rate_percent == Decimal("2.00")
    assert ratio.monitoring_threshold_exceeded is True
    assert ratio.total_lost_principal == Decimal("150.00")
    assert ratio.total_dispute_fees_charged == Decimal("30.00")
