"""In-process background job runner and recurring financial sweep orchestrator."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import AuditService
from app.core.constants import Currency, MerchantStatus
from app.core.identifiers import generate_reference
from app.core.logging import get_logger
from app.models.users_merchants import Merchant
from app.reconciliation.service import ReconciliationService
from app.schemas.reconciliation import ReconciliationRunRequest
from app.schemas.settlements import SettlementScheduleRequest
from app.settlements.service import SettlementService

logger = get_logger(__name__)


class JobStatus(StrEnum):
    """Execution states for PayFlow background tasks."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class JobExecutionRecord:
    """Audit record describing a single background job execution."""

    job_id: str
    job_name: str
    status: JobStatus
    started_at: datetime
    finished_at: datetime | None = None
    attempts: int = 1
    result: dict[str, Any] = field(default_factory=dict)
    error_message: str | None = None


class BackgroundJobRunner:
    """Executes retryable financial & compliance sweep jobs with execution history."""

    def __init__(self, *, max_history: int = 200) -> None:
        self.max_history = max_history
        self._history: list[JobExecutionRecord] = []

    def run_job(
        self,
        job_name: str,
        fn: Callable[[], dict[str, Any]],
        *,
        max_retries: int = 1,
    ) -> JobExecutionRecord:
        """Execute a job callable with bounded retries and track outcome history."""
        started = datetime.now(UTC)
        job_id = generate_reference("job")
        attempts = 0
        last_error: str | None = None

        while attempts < max(1, max_retries):
            attempts += 1
            try:
                output = fn()
                rec = JobExecutionRecord(
                    job_id=job_id,
                    job_name=job_name,
                    status=JobStatus.COMPLETED,
                    started_at=started,
                    finished_at=datetime.now(UTC),
                    attempts=attempts,
                    result=output,
                )
                self._append_history(rec)
                return rec
            except Exception as exc:
                last_error = str(exc)
                logger.warning(
                    "Job %s attempt %s/%s failed: %s",
                    job_name,
                    attempts,
                    max_retries,
                    exc,
                )

        failed = JobExecutionRecord(
            job_id=job_id,
            job_name=job_name,
            status=JobStatus.FAILED,
            started_at=started,
            finished_at=datetime.now(UTC),
            attempts=attempts,
            error_message=last_error,
        )
        self._append_history(failed)
        return failed

    def list_history(self, *, limit: int = 50) -> list[JobExecutionRecord]:
        """Return most recent job executions newest-first."""
        return list(reversed(self._history[-limit:]))

    def _append_history(self, record: JobExecutionRecord) -> None:
        self._history.append(record)
        if len(self._history) > self.max_history:
            del self._history[: len(self._history) - self.max_history]


def run_settlement_sweep(db: Session, *, execute_immediately: bool = False) -> dict[str, Any]:
    """Schedule settlement batches for all verified merchants with unsettled activity."""
    merchants = list(
        db.execute(
            select(Merchant).where(
                Merchant.is_deleted.is_(False),
                Merchant.status == MerchantStatus.VERIFIED.value,
            )
        ).scalars().all()
    )
    svc = SettlementService(db)
    scheduled_refs: list[str] = []
    skipped_count = 0

    for merch in merchants:
        try:
            batch = svc.schedule_settlement(
                SettlementScheduleRequest(
                    merchant_id=merch.id,
                    currency=Currency(merch.settlement_currency),
                ),
                commit=False,
            )
            if execute_immediately:
                batch = svc.execute_settlement(batch.id, commit=False)
            scheduled_refs.append(batch.settlement_reference)
        except Exception:
            skipped_count += 1

    db.commit()
    return {
        "merchants_scanned": len(merchants),
        "batches_created": len(scheduled_refs),
        "merchants_skipped": skipped_count,
        "settlement_references": scheduled_refs,
    }


def run_reconciliation_sweep(
    db: Session,
    *,
    lookback_hours: int = 24,
    actor_user_id: str | None = None,
) -> dict[str, Any]:
    """Execute automated gateway reconciliation across recent transactions."""
    now = datetime.now(UTC)
    start = now - timedelta(hours=lookback_hours)
    svc = ReconciliationService(db)
    batch = svc.run_reconciliation(
        ReconciliationRunRequest(
            period_start=start,
            period_end=now,
            auto_simulate_gateway=True,
        ),
        actor_user_id=actor_user_id,
        commit=True,
    )
    return {
        "batch_reference": batch.batch_reference,
        "matched_count": batch.matched_count,
        "discrepancy_count": batch.discrepancy_count,
        "status": batch.status.value,
    }


def run_audit_retention_sweep(db: Session, *, actor_user_id: str | None = None) -> dict[str, Any]:
    """Purge expired audit log entries past configured retention windows."""
    res = AuditService(db).purge_expired_logs(actor_user_id=actor_user_id, commit=True)
    return {
        "purged_entries": res.purged_entries,
        "cutoff_timestamp": res.cutoff_timestamp.isoformat(),
    }


_global_job_runner = BackgroundJobRunner()


def get_job_runner() -> BackgroundJobRunner:
    """Return global in-process BackgroundJobRunner registry."""
    return _global_job_runner
