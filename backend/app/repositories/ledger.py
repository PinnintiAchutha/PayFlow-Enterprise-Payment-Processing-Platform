"""Repositories for double-entry LedgerAccounts and LedgerEntries."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.constants import LedgerDirection
from app.models.finance_compliance import LedgerAccount, LedgerEntry
from app.repositories.base import BaseRepository

DEBIT_NORMAL_ACCOUNT_TYPES = frozenset({"asset", "expense"})


class LedgerAccountRepository(BaseRepository[LedgerAccount]):
    """Data access and signed balance updates for Chart of Accounts entries."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, LedgerAccount)

    def get_by_code(self, account_code: str) -> LedgerAccount | None:
        """Fetch ledger account by unique account_code."""
        stmt = select(LedgerAccount).where(LedgerAccount.account_code == account_code)
        return self.session.execute(stmt).scalar_one_or_none()

    def list_by_currency(self, currency: str | None = None) -> list[LedgerAccount]:
        """List chart of accounts filtered optionally by currency."""
        stmt = select(LedgerAccount)
        if currency:
            stmt = stmt.where(LedgerAccount.currency == currency)
        stmt = stmt.order_by(LedgerAccount.account_code.asc())
        return list(self.session.execute(stmt).scalars().all())

    def apply_posting(
        self, *, account: LedgerAccount, direction: LedgerDirection, amount: Decimal
    ) -> LedgerAccount:
        """Apply a debit or credit posting using standard accounting normal-balance sign."""
        is_debit_normal = account.account_type.lower() in DEBIT_NORMAL_ACCOUNT_TYPES
        if is_debit_normal:
            delta = amount if direction == LedgerDirection.DEBIT else -amount
        else:
            delta = amount if direction == LedgerDirection.CREDIT else -amount
        account.balance = account.balance + delta
        account.version += 1
        return self.save(account)


class LedgerEntryRepository(BaseRepository[LedgerEntry]):
    """Data access and aggregation queries for immutable LedgerEntry rows."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, LedgerEntry)

    def list_entries(
        self,
        *,
        account_id: str | None = None,
        journal_batch_id: str | None = None,
        reference_type: str | None = None,
        reference_id: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[LedgerEntry], int]:
        """Paginate ledger entries with accounting filters."""
        filters = []
        if account_id:
            filters.append(LedgerEntry.account_id == account_id)
        if journal_batch_id:
            filters.append(LedgerEntry.journal_batch_id == journal_batch_id)
        if reference_type:
            filters.append(LedgerEntry.reference_type == reference_type)
        if reference_id:
            filters.append(LedgerEntry.reference_id == reference_id)
        return self.list_paginated(offset=offset, limit=limit, filters=filters)

    def sum_by_direction(self, account_id: str, direction: LedgerDirection) -> Decimal:
        """Sum all entries for a given account and direction."""
        stmt = select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
            LedgerEntry.account_id == account_id,
            LedgerEntry.direction == direction.value,
        )
        return Decimal(str(self.session.execute(stmt).scalar_one()))
