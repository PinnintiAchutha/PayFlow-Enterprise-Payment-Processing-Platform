"""Unit tests for double-entry LedgerAccountRepository and LedgerEntryRepository."""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import Currency, LedgerDirection
from app.core.identifiers import generate_reference
from app.models.finance_compliance import LedgerAccount, LedgerEntry
from app.repositories.ledger import LedgerAccountRepository, LedgerEntryRepository


def test_ledger_normal_balance_posting_and_entry_queries(db_session: Session) -> None:
    """Asset accounts increase on debit; revenue accounts increase on credit."""
    acct_repo = LedgerAccountRepository(db_session)
    entry_repo = LedgerEntryRepository(db_session)

    cash = LedgerAccount(
        account_code="TEST_ASSET_CASH",
        account_name="Test Cash",
        account_type="asset",
        currency=Currency.USD.value,
    )
    rev = LedgerAccount(
        account_code="TEST_REV_FEES",
        account_name="Test Fee Revenue",
        account_type="revenue",
        currency=Currency.USD.value,
    )
    db_session.add_all([cash, rev])
    db_session.flush()

    acct_repo.apply_posting(account=cash, direction=LedgerDirection.DEBIT, amount=Decimal("50.00"))
    acct_repo.apply_posting(account=rev, direction=LedgerDirection.CREDIT, amount=Decimal("50.00"))

    batch_id = generate_reference("jnl")
    entry_repo.create(
        LedgerEntry(
            entry_reference=generate_reference("ldg"),
            journal_batch_id=batch_id,
            account_id=cash.id,
            direction=LedgerDirection.DEBIT.value,
            amount=Decimal("50.0000"),
            currency="USD",
            reference_type="fee",
            reference_id="fee_1",
        )
    )
    entry_repo.create(
        LedgerEntry(
            entry_reference=generate_reference("ldg"),
            journal_batch_id=batch_id,
            account_id=rev.id,
            direction=LedgerDirection.CREDIT.value,
            amount=Decimal("50.0000"),
            currency="USD",
            reference_type="fee",
            reference_id="fee_1",
        )
    )
    db_session.commit()

    assert cash.balance == Decimal("50.0000")
    assert rev.balance == Decimal("50.0000")
    assert entry_repo.sum_by_direction(cash.id, LedgerDirection.DEBIT) == Decimal("50.0000")
    entries, total = entry_repo.list_entries(journal_batch_id=batch_id)
    assert total == 2
    assert len(entries) == 2
