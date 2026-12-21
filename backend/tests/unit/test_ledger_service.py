"""Unit tests for double-entry LedgerService, unbalanced rejection, and trial balance."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import Currency, LedgerDirection
from app.core.exceptions import ValidationError
from app.schemas.ledger import JournalLineInput, JournalPostRequest
from app.services.ledger_service import LedgerService


def test_ledger_rejects_unbalanced_journal(db_session: Session) -> None:
    """Any journal whose debits != credits must be rejected cleanly."""
    svc = LedgerService(db_session)
    svc.ensure_system_accounts(Currency.USD)
    db_session.commit()

    with pytest.raises(ValidationError):
        svc.post_journal(
            JournalPostRequest(
                currency=Currency.USD,
                reference_type="manual",
                reference_id="man_1",
                lines=[
                    JournalLineInput(
                        account_code="ASSET_PLATFORM_CLEARING_USD",
                        direction=LedgerDirection.DEBIT,
                        amount=Decimal("100.00"),
                    ),
                    JournalLineInput(
                        account_code="LIAB_MERCHANT_PAYABLES_USD",
                        direction=LedgerDirection.CREDIT,
                        amount=Decimal("90.00"),
                    ),
                ],
            )
        )


def test_payment_capture_refund_and_trial_balance(db_session: Session) -> None:
    """Automated payment, refund, and settlement journals maintain balanced trial balance."""
    svc = LedgerService(db_session)

    # $100 payment with $2.80 fee and $97.20 merchant net
    svc.record_payment_capture_journal(
        payment_reference="pay_jnl_1",
        gross_amount=Decimal("100.00"),
        fee_amount=Decimal("2.80"),
        net_amount=Decimal("97.20"),
        currency=Currency.USD,
        commit=True,
    )
    # $20 partial refund
    svc.record_refund_journal(
        refund_reference="ref_jnl_1",
        refund_amount=Decimal("20.00"),
        currency=Currency.USD,
        commit=True,
    )

    tb = svc.generate_trial_balance(Currency.USD)
    assert tb.is_balanced is True
    assert tb.total_debits == Decimal("120.0000")
    assert tb.total_credits == Decimal("120.0000")

    by_code = {line.account_code: line for line in tb.accounts}
    assert by_code["ASSET_PLATFORM_CLEARING_USD"].net_balance == Decimal("80.0000")
    assert by_code["LIAB_MERCHANT_PAYABLES_USD"].net_balance == Decimal("77.2000")
    assert by_code["REV_PLATFORM_FEES_USD"].net_balance == Decimal("2.8000")
