"""Repositories for merchant settlement batches, line items, and eligible transactions."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import SettlementStatus, TransactionStatus, TransactionType
from app.models.finance_compliance import Settlement, SettlementItem
from app.models.payments_wallets import Transaction
from app.repositories.base import BaseRepository


class SettlementRepository(BaseRepository[Settlement]):
    """Data access for merchant settlement batches and payout summaries."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, Settlement)

    def get_by_reference(self, settlement_reference: str) -> Settlement | None:
        """Fetch a settlement batch by external settlement reference."""
        stmt = (
            select(Settlement)
            .options(selectinload(Settlement.items))
            .where(Settlement.settlement_reference == settlement_reference)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def get_with_items(self, settlement_id: str) -> Settlement | None:
        """Fetch a settlement batch eagerly loading its item rows."""
        stmt = (
            select(Settlement)
            .options(selectinload(Settlement.items))
            .where(Settlement.id == settlement_id)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def list_settlements(
        self,
        *,
        offset: int = 0,
        limit: int = 20,
        merchant_id: str | None = None,
        status: SettlementStatus | None = None,
        currency: str | None = None,
    ) -> tuple[list[Settlement], int]:
        """List paginated settlement batches filtered by merchant, status, or currency."""
        filters: list[object] = []
        if merchant_id is not None:
            filters.append(Settlement.merchant_id == merchant_id)
        if status is not None:
            filters.append(Settlement.status == status.value)
        if currency is not None:
            filters.append(Settlement.currency == currency)

        return self.list_paginated(
            offset=offset,
            limit=limit,
            filters=filters,
            order_by=Settlement.created_at.desc(),
        )

    def list_unsettled_eligible_transactions(
        self,
        *,
        merchant_id: str,
        currency: str,
        cutoff_at: datetime | None = None,
    ) -> list[Transaction]:
        """Return completed, unsettled payment/refund transactions eligible for batching."""
        stmt = (
            select(Transaction)
            .where(
                Transaction.merchant_id == merchant_id,
                Transaction.currency == currency,
                Transaction.settled.is_(False),
                Transaction.status == TransactionStatus.COMPLETED.value,
                Transaction.transaction_type.in_(
                    [TransactionType.PAYMENT.value, TransactionType.REFUND.value]
                ),
            )
            .order_by(Transaction.created_at.asc())
        )
        if cutoff_at is not None:
            stmt = stmt.where(Transaction.created_at <= cutoff_at)
        return list(self.session.execute(stmt).scalars().all())

    def summarize_settlements(self, *, merchant_id: str | None = None) -> dict[str, object]:
        """Aggregate settlement counts and settled volume totals."""
        base_filters = [Settlement.merchant_id == merchant_id] if merchant_id else []

        status_stmt = select(Settlement.status, func.count()).group_by(Settlement.status)
        totals_stmt = select(
            func.count(),
            func.coalesce(func.sum(Settlement.gross_amount), 0),
            func.coalesce(func.sum(Settlement.fee_amount), 0),
            func.coalesce(func.sum(Settlement.refund_deductions), 0),
            func.coalesce(func.sum(Settlement.net_payout_amount), 0),
        ).where(Settlement.status == SettlementStatus.SETTLED.value)

        for cond in base_filters:
            status_stmt = status_stmt.where(cond)
            totals_stmt = totals_stmt.where(cond)

        status_counts = {
            row[0]: int(row[1]) for row in self.session.execute(status_stmt).all()
        }
        settled_count, gross_sum, fee_sum, refund_sum, net_sum = self.session.execute(
            totals_stmt
        ).one()
        return {
            "total_batches": sum(status_counts.values()),
            "settled_batches": int(settled_count or 0),
            "status_counts": status_counts,
            "total_gross_settled": Decimal(str(gross_sum)),
            "total_fees_settled": Decimal(str(fee_sum)),
            "total_refund_deductions": Decimal(str(refund_sum)),
            "total_net_payouts": Decimal(str(net_sum)),
        }


class SettlementItemRepository(BaseRepository[SettlementItem]):
    """Data access for individual transaction settlement line items."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, SettlementItem)

    def list_by_settlement(self, settlement_id: str) -> list[SettlementItem]:
        """Fetch all settlement items belonging to a settlement batch."""
        stmt = select(SettlementItem).where(SettlementItem.settlement_id == settlement_id)
        return list(self.session.execute(stmt).scalars().all())
