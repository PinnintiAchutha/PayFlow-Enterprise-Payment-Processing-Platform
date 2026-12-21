"""Reconciliation orchestration service for batch execution and discrepancy resolution."""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import ReconciliationStatus, TransactionStatus, TransactionType
from app.core.exceptions import ConflictError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount
from app.models.finance_compliance import ReconciliationBatch, ReconciliationRecord
from app.models.payments_wallets import Transaction
from app.reconciliation.engine import (
    GatewaySnapshot,
    InternalSnapshot,
    ReconciliationMatcher,
)
from app.repositories.payments import TransactionRepository
from app.repositories.reconciliation import (
    ReconciliationBatchRepository,
    ReconciliationRecordRepository,
)
from app.schemas.reconciliation import (
    ReconciliationBatchDetailResponse,
    ReconciliationRecordResponse,
    ReconciliationResolveRequest,
    ReconciliationRunRequest,
    ReconciliationSummaryResponse,
)
from app.services.base import BaseService


class ReconciliationService(BaseService):
    """Runs reconciliation comparisons, updates transaction statuses, and resolves discrepancies."""

    def __init__(
        self,
        session: Session,
        *,
        matcher: ReconciliationMatcher | None = None,
    ) -> None:
        super().__init__(session)
        self.batches = ReconciliationBatchRepository(session)
        self.records = ReconciliationRecordRepository(session)
        self.transactions = TransactionRepository(session)
        self.matcher = matcher or ReconciliationMatcher()

    def run_reconciliation(
        self,
        payload: ReconciliationRunRequest,
        *,
        actor_user_id: str | None = None,
        commit: bool = True,
    ) -> ReconciliationBatchDetailResponse:
        """Compare internal period transactions against provided or simulated gateway records."""
        period_rows = self.batches.list_period_transactions(
            period_start=payload.period_start,
            period_end=payload.period_end,
        )

        tx_by_id: dict[str, Transaction] = {}
        internal_snapshots: list[InternalSnapshot] = []
        for tx, payment_ref in period_rows:
            tx_by_id[tx.id] = tx
            ref_key = (
                payment_ref or tx.transaction_reference
                if tx.transaction_type == TransactionType.PAYMENT.value
                else tx.transaction_reference
            )
            internal_snapshots.append(
                InternalSnapshot(
                    transaction_id=tx.id,
                    payment_reference=ref_key,
                    amount=tx.amount,
                    status=tx.status,
                    currency=tx.currency,
                )
            )

        if payload.gateway_records is not None:
            gateway_snapshots = [
                GatewaySnapshot(
                    payment_reference=item.payment_reference,
                    gateway_amount=item.gateway_amount,
                    gateway_status=item.gateway_status,
                )
                for item in payload.gateway_records
            ]
        elif payload.auto_simulate_gateway:
            gateway_snapshots = [
                GatewaySnapshot(
                    payment_reference=snap.payment_reference,
                    gateway_amount=snap.amount,
                    gateway_status=snap.status,
                )
                for snap in internal_snapshots
                if snap.status == TransactionStatus.COMPLETED.value
            ]
        else:
            gateway_snapshots = []

        if not internal_snapshots and not gateway_snapshots:
            raise ValidationError(
                "No internal transactions or gateway records found for the selected period."
            )

        outcomes = self.matcher.compare(internal_snapshots, gateway_snapshots)
        matched_count = sum(1 for r in outcomes if r.status == ReconciliationStatus.MATCHED)
        discrepancy_count = sum(
            1 for r in outcomes if r.status == ReconciliationStatus.DISCREPANCY
        )

        batch_status = (
            ReconciliationStatus.DISCREPANCY.value
            if discrepancy_count > 0
            else ReconciliationStatus.MATCHED.value
        )
        batch = ReconciliationBatch(
            batch_reference=generate_reference("rcn"),
            period_start=payload.period_start,
            period_end=payload.period_end,
            total_internal_count=len(internal_snapshots),
            total_gateway_count=len(gateway_snapshots),
            matched_count=matched_count,
            discrepancy_count=discrepancy_count,
            status=batch_status,
            run_by=actor_user_id,
        )
        self.batches.create(batch)

        for outcome in outcomes:
            rec = ReconciliationRecord(
                batch_id=batch.id,
                transaction_id=outcome.transaction_id,
                payment_reference=outcome.payment_reference,
                internal_amount=outcome.internal_amount,
                gateway_amount=outcome.gateway_amount,
                status=outcome.status.value,
                discrepancy_type=outcome.discrepancy_type,
            )
            self.records.create(rec, flush=False)
            if outcome.transaction_id and outcome.transaction_id in tx_by_id:
                tx = tx_by_id[outcome.transaction_id]
                tx.reconciliation_status = outcome.status.value
                self.session.add(tx)

        self.session.flush()
        if commit:
            self.session.commit()
        refreshed = self.batches.get_with_records(batch.id)
        return ReconciliationBatchDetailResponse.model_validate(refreshed)

    def resolve_discrepancy(
        self,
        record_id: str,
        payload: ReconciliationResolveRequest,
        *,
        actor_user_id: str,
        commit: bool = True,
    ) -> ReconciliationRecordResponse:
        """Resolve a discrepancy record and mark batch resolved when none remain."""
        record = self.records.get_or_404(record_id, resource_name="ReconciliationRecord")
        if record.status != ReconciliationStatus.DISCREPANCY.value:
            raise ConflictError(
                f"Cannot resolve reconciliation record in status '{record.status}'.",
                details={"record_id": record.id, "status": record.status},
            )

        record.status = ReconciliationStatus.RESOLVED.value
        record.resolution_notes = payload.resolution_notes
        record.resolved_by = actor_user_id
        record.resolved_at = datetime.now(UTC)
        self.records.save(record)

        if record.transaction_id is not None:
            tx = self.transactions.get_by_id(record.transaction_id)
            if tx is not None:
                tx.reconciliation_status = ReconciliationStatus.RESOLVED.value
                self.session.add(tx)

        unresolved = self.records.count_unresolved_discrepancies(record.batch_id)
        batch = self.batches.get_or_404(record.batch_id, resource_name="ReconciliationBatch")
        if unresolved == 0 and batch.status == ReconciliationStatus.DISCREPANCY.value:
            batch.status = ReconciliationStatus.RESOLVED.value
            self.batches.save(batch)

        if commit:
            self.session.commit()
        return ReconciliationRecordResponse.model_validate(record)

    def get_batch(self, batch_id: str) -> ReconciliationBatchDetailResponse:
        """Retrieve a reconciliation batch with its per-record findings."""
        batch = self.batches.get_with_records(batch_id)
        if batch is None:
            from app.core.exceptions import NotFoundError

            raise NotFoundError("ReconciliationBatch not found.", details={"id": batch_id})
        return ReconciliationBatchDetailResponse.model_validate(batch)

    def list_batches(
        self,
        *,
        offset: int,
        limit: int,
        status: ReconciliationStatus | None = None,
    ) -> tuple[list[ReconciliationBatch], int]:
        """List paginated reconciliation batches."""
        return self.batches.list_batches(offset=offset, limit=limit, status=status)

    def list_records(
        self,
        *,
        offset: int,
        limit: int,
        batch_id: str | None = None,
        status: ReconciliationStatus | None = None,
        discrepancy_type: str | None = None,
    ) -> tuple[list[ReconciliationRecord], int]:
        """List paginated reconciliation records with filters."""
        return self.records.list_records(
            offset=offset,
            limit=limit,
            batch_id=batch_id,
            status=status,
            discrepancy_type=discrepancy_type,
        )

    def get_summary(self) -> ReconciliationSummaryResponse:
        """Return aggregate reconciliation batch and match rate metrics."""
        summary = self.batches.summarize()
        batch_counts: dict[str, int] = summary["batch_status_counts"]  # type: ignore[assignment]
        rec_counts: dict[str, int] = summary["record_status_counts"]  # type: ignore[assignment]
        total_records = int(summary["total_records"])  # type: ignore[arg-type]
        matched = rec_counts.get(ReconciliationStatus.MATCHED.value, 0)
        match_rate = (
            quantize_amount((Decimal(matched) / Decimal(total_records)) * Decimal("100"))
            if total_records > 0
            else Decimal("0.00")
        )
        return ReconciliationSummaryResponse(
            total_batches=int(summary["total_batches"]),  # type: ignore[arg-type]
            matched_batches=batch_counts.get(ReconciliationStatus.MATCHED.value, 0),
            discrepancy_batches=batch_counts.get(ReconciliationStatus.DISCREPANCY.value, 0),
            resolved_batches=batch_counts.get(ReconciliationStatus.RESOLVED.value, 0),
            total_records=total_records,
            matched_records=matched,
            unresolved_discrepancy_records=rec_counts.get(
                ReconciliationStatus.DISCREPANCY.value, 0
            ),
            resolved_discrepancy_records=rec_counts.get(ReconciliationStatus.RESOLVED.value, 0),
            match_rate_percent=match_rate,
        )
