"""Repositories for reconciliation batches, discrepancy records, and period snapshots."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import ReconciliationStatus, TransactionType
from app.models.finance_compliance import ReconciliationBatch, ReconciliationRecord
from app.models.payments_wallets import Payment, Transaction
from app.repositories.base import BaseRepository


class ReconciliationBatchRepository(BaseRepository[ReconciliationBatch]):
    """Data access for reconciliation batch runs and summaries."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, ReconciliationBatch)

    def get_by_reference(self, batch_reference: str) -> ReconciliationBatch | None:
        """Fetch a reconciliation batch by its unique reference."""
        stmt = (
            select(ReconciliationBatch)
            .options(selectinload(ReconciliationBatch.records))
            .where(ReconciliationBatch.batch_reference == batch_reference)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def get_with_records(self, batch_id: str) -> ReconciliationBatch | None:
        """Fetch a batch eagerly loading its reconciliation records."""
        stmt = (
            select(ReconciliationBatch)
            .options(selectinload(ReconciliationBatch.records))
            .where(ReconciliationBatch.id == batch_id)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def list_batches(
        self,
        *,
        offset: int = 0,
        limit: int = 20,
        status: ReconciliationStatus | None = None,
    ) -> tuple[list[ReconciliationBatch], int]:
        """List paginated reconciliation batches with optional status filter."""
        filters = [ReconciliationBatch.status == status.value] if status is not None else []
        return self.list_paginated(
            offset=offset,
            limit=limit,
            filters=filters,
            order_by=ReconciliationBatch.created_at.desc(),
        )

    def list_period_transactions(
        self,
        *,
        period_start: datetime,
        period_end: datetime,
    ) -> list[tuple[Transaction, str | None]]:
        """Return payment/refund transactions within ``[period_start, period_end]``."""
        stmt = (
            select(Transaction, Payment.payment_reference)
            .outerjoin(Payment, Transaction.payment_id == Payment.id)
            .where(
                Transaction.created_at >= period_start,
                Transaction.created_at <= period_end,
                Transaction.transaction_type.in_(
                    [TransactionType.PAYMENT.value, TransactionType.REFUND.value]
                ),
            )
            .order_by(Transaction.created_at.asc())
        )
        return [(row[0], row[1]) for row in self.session.execute(stmt).all()]

    def summarize(self) -> dict[str, object]:
        """Aggregate batch counts and record discrepancy metrics across all runs."""
        batch_stmt = select(ReconciliationBatch.status, func.count()).group_by(
            ReconciliationBatch.status
        )
        rec_stmt = select(ReconciliationRecord.status, func.count()).group_by(
            ReconciliationRecord.status
        )
        batch_counts = {
            row[0]: int(row[1]) for row in self.session.execute(batch_stmt).all()
        }
        record_counts = {
            row[0]: int(row[1]) for row in self.session.execute(rec_stmt).all()
        }
        return {
            "total_batches": sum(batch_counts.values()),
            "batch_status_counts": batch_counts,
            "total_records": sum(record_counts.values()),
            "record_status_counts": record_counts,
        }


class ReconciliationRecordRepository(BaseRepository[ReconciliationRecord]):
    """Data access for per-transaction reconciliation records and discrepancies."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, ReconciliationRecord)

    def list_records(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        batch_id: str | None = None,
        status: ReconciliationStatus | None = None,
        discrepancy_type: str | None = None,
    ) -> tuple[list[ReconciliationRecord], int]:
        """List reconciliation records with optional batch, status, or discrepancy filters."""
        filters: list[object] = []
        if batch_id is not None:
            filters.append(ReconciliationRecord.batch_id == batch_id)
        if status is not None:
            filters.append(ReconciliationRecord.status == status.value)
        if discrepancy_type is not None:
            filters.append(ReconciliationRecord.discrepancy_type == discrepancy_type)

        return self.list_paginated(
            offset=offset,
            limit=limit,
            filters=filters,
            order_by=ReconciliationRecord.created_at.desc(),
        )

    def count_unresolved_discrepancies(self, batch_id: str) -> int:
        """Count records in a batch still flagged with unresolved discrepancies."""
        stmt = (
            select(func.count())
            .select_from(ReconciliationRecord)
            .where(
                ReconciliationRecord.batch_id == batch_id,
                ReconciliationRecord.status == ReconciliationStatus.DISCREPANCY.value,
            )
        )
        return int(self.session.execute(stmt).scalar_one())
