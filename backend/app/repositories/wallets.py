"""Repositories for virtual Wallets and WalletTransactions with double-spend guards."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, InsufficientFundsError
from app.models.payments_wallets import Wallet, WalletTransaction
from app.repositories.base import BaseRepository


class WalletRepository(BaseRepository[Wallet]):
    """Data access and atomic optimistic-locked balance updates for Wallets."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, Wallet)

    def get_by_reference(self, wallet_reference: str) -> Wallet | None:
        """Fetch a wallet by unique wallet_reference."""
        stmt = select(Wallet).where(Wallet.wallet_reference == wallet_reference)
        return self.session.execute(stmt).scalar_one_or_none()

    def get_by_owner_currency_type(
        self, *, owner_user_id: str, currency: str, wallet_type: str = "customer"
    ) -> Wallet | None:
        """Fetch wallet matching owner, currency, and wallet type."""
        stmt = select(Wallet).where(
            Wallet.owner_user_id == owner_user_id,
            Wallet.currency == currency,
            Wallet.wallet_type == wallet_type,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def list_for_owner(self, owner_user_id: str) -> list[Wallet]:
        """List all wallets owned by a user."""
        stmt = (
            select(Wallet)
            .where(Wallet.owner_user_id == owner_user_id)
            .order_by(Wallet.created_at.desc())
        )
        return list(self.session.execute(stmt).scalars().all())

    def atomic_adjust_balance(
        self,
        *,
        wallet: Wallet,
        delta: Decimal,
    ) -> Wallet:
        """Atomically apply a signed balance delta using optimistic version locking.

        Raises InsufficientFundsError if debit exceeds available_balance, or
        ConflictError if a concurrent transaction modified the row version.
        """
        new_balance = wallet.available_balance + delta
        if new_balance < Decimal("0"):
            raise InsufficientFundsError(
                "Insufficient wallet available balance.",
                details={
                    "available_balance": str(wallet.available_balance),
                    "requested_debit": str(abs(delta)),
                },
            )

        stmt = (
            update(Wallet)
            .where(
                Wallet.id == wallet.id,
                Wallet.version == wallet.version,
                Wallet.available_balance + delta >= Decimal("0"),
            )
            .values(
                available_balance=new_balance,
                version=wallet.version + 1,
                updated_at=datetime.now(UTC),
            )
        )
        result = self.session.execute(stmt)
        if result.rowcount != 1:
            raise ConflictError(
                "Concurrent wallet modification detected; please retry safely.",
                details={"wallet_id": wallet.id},
            )
        self.session.refresh(wallet)
        return wallet


class WalletTransactionRepository(BaseRepository[WalletTransaction]):
    """Data access and limit aggregation for WalletTransaction logs."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, WalletTransaction)

    def list_for_wallet(
        self,
        wallet_id: str,
        *,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[WalletTransaction], int]:
        """Paginate wallet ledger movements newest first."""
        return self.list_paginated(
            offset=offset,
            limit=limit,
            filters=[WalletTransaction.wallet_id == wallet_id],
        )

    def sum_debits_since(self, wallet_id: str, since: datetime) -> Decimal:
        """Sum total debit movements for a wallet since the specified UTC timestamp."""
        stmt = select(func.coalesce(func.sum(WalletTransaction.amount), 0)).where(
            WalletTransaction.wallet_id == wallet_id,
            WalletTransaction.operation_type == "debit",
            WalletTransaction.created_at >= since,
        )
        return Decimal(str(self.session.execute(stmt).scalar_one()))

    def sum_debits_last_24h(self, wallet_id: str) -> Decimal:
        """Sum total debits over the trailing 24-hour window."""
        return self.sum_debits_since(wallet_id, datetime.now(UTC) - timedelta(hours=24))

    def sum_debits_last_30d(self, wallet_id: str) -> Decimal:
        """Sum total debits over the trailing 30-day window."""
        return self.sum_debits_since(wallet_id, datetime.now(UTC) - timedelta(days=30))
