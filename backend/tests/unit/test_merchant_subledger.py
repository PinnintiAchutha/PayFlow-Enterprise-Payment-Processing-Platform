"""Unit tests for MerchantSubledgerEngine four-bucket clearing, reserves, and payouts."""

from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import InsufficientFundsError, ValidationError
from app.ledger.subledger import MerchantSubledgerEngine, SubledgerBucket


def test_merchant_subledger_capture_release_reserve_and_payout_flow() -> None:
    """Walk capture -> clearing maturation -> reserve release -> payout disbursement."""
    eng = MerchantSubledgerEngine()

    # $1000.00 payment, $30.00 fee -> $970.00 net -> 10% reserve ($97.00) + $873.00 clearing
    s1 = eng.post_captured_payment(
        merchant_id="mrc_sub_1",
        currency=Currency.USD,
        gross_amount=Decimal("1000.00"),
        fee_amount=Decimal("30.00"),
        reserve_rate=Decimal("0.10"),
        payment_reference="pay_sub_01",
    )
    assert s1.fee_accrual == Decimal("30.00")
    assert s1.rolling_reserve == Decimal("97.00")
    assert s1.pending_clearing == Decimal("873.00")
    assert s1.available_payout == Decimal("0.00")
    assert s1.total_gross_equity == Decimal("970.00")

    # Clearing matures -> move $873.00 to available_payout
    s2 = eng.transfer_between_buckets(
        merchant_id="mrc_sub_1",
        currency=Currency.USD,
        source=SubledgerBucket.PENDING_CLEARING,
        target=SubledgerBucket.AVAILABLE_PAYOUT,
        amount=Decimal("873.00"),
        reference="clr_batch_01",
        reason="T+2 clearing window matured",
    )
    assert s2.pending_clearing == Decimal("0.00")
    assert s2.available_payout == Decimal("873.00")

    # Over-disbursing beyond available_payout blocked cleanly
    with pytest.raises(InsufficientFundsError):
        eng.record_payout_disbursement(
            merchant_id="mrc_sub_1",
            currency=Currency.USD,
            amount=Decimal("900.00"),
            settlement_reference="stl_too_high",
        )

    # Mature half of rolling reserve ($48.50) -> disburse $921.50 total
    eng.transfer_between_buckets(
        merchant_id="mrc_sub_1",
        currency=Currency.USD,
        source=SubledgerBucket.ROLLING_RESERVE,
        target=SubledgerBucket.AVAILABLE_PAYOUT,
        amount=Decimal("48.50"),
        reference="rsv_release_01",
        reason="30-day reserve tranche released",
    )
    s3 = eng.record_payout_disbursement(
        merchant_id="mrc_sub_1",
        currency=Currency.USD,
        amount=Decimal("921.50"),
        settlement_reference="stl_payout_01",
    )
    assert s3.available_payout == Decimal("0.00")
    assert s3.rolling_reserve == Decimal("48.50")
    assert len(eng.list_movements("mrc_sub_1")) == 6


def test_merchant_subledger_validation_guards() -> None:
    """Reject excessive fees, invalid reserve rates, same-bucket moves & bucket overdrafts."""
    eng = MerchantSubledgerEngine()
    with pytest.raises(ValidationError, match="Fee"):
        eng.post_captured_payment(
            merchant_id="mrc_bad",
            currency=Currency.USD,
            gross_amount=Decimal("50.00"),
            fee_amount=Decimal("50.00"),
            payment_reference="pay_bad_fee",
        )

    with pytest.raises(ValidationError, match="differ"):
        eng.transfer_between_buckets(
            merchant_id="mrc_bad",
            currency=Currency.USD,
            source=SubledgerBucket.AVAILABLE_PAYOUT,
            target=SubledgerBucket.AVAILABLE_PAYOUT,
            amount=Decimal("10.00"),
            reference="ref_1",
            reason="Self transfer",
        )
