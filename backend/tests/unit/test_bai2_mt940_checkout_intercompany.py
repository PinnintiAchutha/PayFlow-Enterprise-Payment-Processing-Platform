"""Unit tests for BAI2/MT940 parsers, 3DS2 checkout sessions, and intercompany consolidation."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.ledger.intercompany_elim import (
    IntercompanyBooking,
    IntercompanyEliminationEngine,
)
from app.payments.checkout_session import (
    CheckoutLineItem,
    CheckoutSessionEngine,
    CheckoutSessionStatus,
)
from app.reconciliation.statement_parser import BankStatementParser


def test_parse_bai2_valid_continuity_and_continuation_records() -> None:
    """Parse multi-record BAI2 feed checking implied decimals, 88 notes, and closing parity."""
    sample_bai2 = "\n".join(
        [
            "01,PAYFLOW01,BANKUS33,261222,1200,001/",
            "02,BANKUS33,CORP01,1,261222,1200,USD/",
            "03,ACCT-USD-9001,USD,010,100000,,,015,145000,,/",
            "16,175,50000,,BANKREF1,CUSTREF1,Customer card batch credit/",
            "88,Settlement batch STL-1001/",
            "16,475,5000,,BANKREF2,FEE01,Acquirer clearing fee/",
            "49,145000,2/",
            "98,145000,1,7/",
            "99,145000,1,8/",
        ]
    )
    parsed = BankStatementParser.parse_bai2(sample_bai2)
    assert parsed.format_name == "BAI2"
    assert parsed.account_identifier == "ACCT-USD-9001"
    assert parsed.currency == Currency.USD
    assert parsed.opening_balance == Decimal("1000.0000")
    assert parsed.closing_balance == Decimal("1450.0000")
    assert parsed.total_credits == Decimal("500.0000")
    assert parsed.total_debits == Decimal("50.0000")
    assert parsed.computed_closing_balance == Decimal("1450.0000")
    assert parsed.balance_checksum_valid is True
    assert len(parsed.transactions) == 2
    assert "Settlement batch STL-1001" in parsed.transactions[0].narrative


def test_parse_bai2_rejects_malformed_or_missing_summary() -> None:
    """Verify BAI2 parser rejects empty, negative, or header-incomplete feeds."""
    with pytest.raises(ValidationError):
        BankStatementParser.parse_bai2("   ")
    with pytest.raises(ValidationError):
        BankStatementParser.parse_bai2("01,A,B,261222,1200/\n16,175,5000/")
    with pytest.raises(ValidationError):
        BankStatementParser.parse_bai2("03,ACC,USD,010,1000,,,015,1000/\n16,175,-500/")


def test_parse_mt940_statement_with_credits_debits_and_mismatch_detection() -> None:
    """Parse SWIFT MT940 :20:/:25:/:60F:/:61:/:86:/:62F: lines and verify parity."""
    sample_mt940 = "\n".join(
        [
            ":20:MT940-20261222",
            ":25:EUR-CORP-7788",
            ":60F:C261222EUR2000,50",
            ":61:2612221222C350,25NTRFREF-CR1//BANK-A",
            ":86:Incoming SEPA instant settlement",
            ":61:2612221222D100,00NCHGREF-DR1//BANK-B",
            ":86:Interbank wire fee",
            ":62F:C261222EUR2250,75",
        ]
    )
    parsed = BankStatementParser.parse_mt940(sample_mt940)
    assert parsed.format_name == "MT940"
    assert parsed.currency == Currency.EUR
    assert parsed.opening_balance == Decimal("2000.5000")
    assert parsed.closing_balance == Decimal("2250.7500")
    assert parsed.total_credits == Decimal("350.2500")
    assert parsed.total_debits == Decimal("100.0000")
    assert parsed.balance_checksum_valid is True
    assert len(parsed.transactions) == 2
    assert parsed.transactions[0].bank_reference == "BANK-A"

    tampered = sample_mt940.replace(":62F:C261222EUR2250,75", ":62F:C261222EUR9999,00")
    mismatch = BankStatementParser.parse_mt940(tampered)
    assert mismatch.balance_checksum_valid is False


def test_checkout_session_engine_3ds2_flow_retries_and_expiry() -> None:
    """Exercise checkout basket totals, idempotency, 3DS2 lockouts, and expiry."""
    engine = CheckoutSessionEngine()
    now = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)

    items = [
        CheckoutLineItem(
            sku="PLAN-PRO", description="Pro Seat", quantity=2, unit_price=Decimal("120.00")
        ),
        CheckoutLineItem(
            sku="ADDON-KYC", description="KYC Pack", quantity=1, unit_price=Decimal("35.00")
        ),
    ]
    sess1 = engine.create_session(
        merchant_id="mrc_test_01",
        currency=Currency.USD,
        line_items=items,
        tax_amount="15.00",
        shipping_amount="10.00",
        three_ds_threshold="250.00",
        idempotency_key="chk-idem-1",
        now=now,
    )
    sess2 = engine.create_session(
        merchant_id="mrc_test_01",
        currency=Currency.USD,
        line_items=items,
        idempotency_key="chk-idem-1",
        now=now,
    )
    assert sess1.session_reference == sess2.session_reference
    assert sess1.subtotal_amount == Decimal("275.0000")
    assert sess1.total_amount == Decimal("300.0000")
    assert sess1.require_3ds is True

    # Cannot complete prior to 3DS step-up
    with pytest.raises(ConflictError):
        engine.complete_checkout(sess1.session_reference, payment_reference="pay_1", now=now)

    ch = engine.start_3ds_challenge(sess1.session_reference, simulated_otp="778899", now=now)
    assert ch.status == "pending"
    assert sess1.status == CheckoutSessionStatus.AWAITING_3DS

    with pytest.raises(ValidationError):
        engine.verify_3ds_challenge(sess1.session_reference, submitted_otp="000000", now=now)
    assert sess1.challenge is not None and sess1.challenge.attempts == 1

    authed = engine.verify_3ds_challenge(
        sess1.session_reference, submitted_otp="778899", now=now
    )
    assert authed.status == CheckoutSessionStatus.AUTHORIZED
    done = engine.complete_checkout(
        sess1.session_reference, payment_reference="pay_ref_9001", now=now
    )
    assert done.status == CheckoutSessionStatus.COMPLETED
    assert done.payment_reference == "pay_ref_9001"

    # Low-value checkout below 3DS threshold skips 3DS requirement cleanly
    low = engine.create_session(
        merchant_id="mrc_test_02",
        currency=Currency.USD,
        line_items=[
            CheckoutLineItem(
                sku="MINI", description="Mini", quantity=1, unit_price=Decimal("20.00")
            )
        ],
        three_ds_threshold="250.00",
        ttl_minutes=5,
        now=now,
    )
    assert low.require_3ds is False
    expired_count = engine.expire_stale_sessions(now=now + timedelta(minutes=10))
    assert expired_count == 1
    assert low.status == CheckoutSessionStatus.EXPIRED

    with pytest.raises(NotFoundError):
        engine.get_session("chk_missing")


def test_intercompany_elimination_engine_matches_and_flags_breaks() -> None:
    """Verify reciprocal intercompany elimination parity and asymmetric break reporting."""
    bookings = [
        IntercompanyBooking(
            booking_id="b1",
            legal_entity="PAYFLOW-US",
            counterparty_entity="PAYFLOW-EU",
            direction="due_from",
            amount=Decimal("10000.00"),
            currency=Currency.USD,
            reference_key="IC-2026-Q4-01",
        ),
        IntercompanyBooking(
            booking_id="b2",
            legal_entity="PAYFLOW-EU",
            counterparty_entity="PAYFLOW-US",
            direction="due_to",
            amount=Decimal("10000.00"),
            currency=Currency.USD,
            reference_key="IC-2026-Q4-01",
        ),
        IntercompanyBooking(
            booking_id="b3",
            legal_entity="PAYFLOW-US",
            counterparty_entity="PAYFLOW-UK",
            direction="due_from",
            amount=Decimal("5000.00"),
            currency=Currency.USD,
            reference_key="IC-2026-Q4-02",
        ),
        IntercompanyBooking(
            booking_id="b4",
            legal_entity="PAYFLOW-UK",
            counterparty_entity="PAYFLOW-US",
            direction="due_to",
            amount=Decimal("4950.00"),
            currency=Currency.USD,
            reference_key="IC-2026-Q4-02",
        ),
    ]
    report = IntercompanyEliminationEngine.reconcile_and_eliminate(
        bookings, currency=Currency.USD, tolerance="0.01", now=datetime.now(UTC)
    )
    assert report.matched_pairs_count == 1
    assert report.total_eliminated_volume == Decimal("10000.0000")
    assert len(report.breaks) == 1
    assert report.breaks[0].variance_amount == Decimal("50.0000")
    assert report.breaks[0].reason == "asymmetric_intercompany_amount"
    assert report.clean_consolidation is False
    assert date(2026, 12, 22).year == 2026
