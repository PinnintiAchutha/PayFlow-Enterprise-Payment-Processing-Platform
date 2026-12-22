"""Fiscal accounting period close engine, cut-off locking & close checklist controls."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference, hash_request_payload


class PeriodStatus(StrEnum):
    """Fiscal accounting period lock states."""

    OPEN = "open"
    SOFT_CLOSED = "soft_closed"
    HARD_LOCKED = "hard_locked"


@dataclass
class AccountingPeriod:
    """Monthly or quarterly accounting period state and certification metadata."""

    period_code: str  # e.g. 2026-11
    start_date: date
    end_date: date
    status: PeriodStatus
    checklist_completed: dict[str, bool] = field(default_factory=dict)
    certification_hash: str | None = None
    closed_by: str | None = None
    closed_at: datetime | None = None


class AccountingPeriodCloseEngine:
    """Enforces GAAP close checklists and prevents backdated postings in locked books."""

    REQUIRED_CLOSE_TASKS: tuple[str, ...] = (
        "trial_balance_verified",
        "reconciliation_discrepancies_cleared",
        "fx_revaluation_posted",
        "pending_settlements_accrued",
    )

    def __init__(self) -> None:
        self._periods: dict[str, AccountingPeriod] = {}

    def open_period(
        self, *, period_code: str, start_date: date, end_date: date
    ) -> AccountingPeriod:
        """Register a new open fiscal accounting period."""
        if period_code in self._periods:
            raise ConflictError(f"Accounting period '{period_code}' already exists.")
        if end_date < start_date:
            raise ValidationError("end_date cannot precede start_date.")

        checklist = {task: False for task in self.REQUIRED_CLOSE_TASKS}
        period = AccountingPeriod(
            period_code=period_code,
            start_date=start_date,
            end_date=end_date,
            status=PeriodStatus.OPEN,
            checklist_completed=checklist,
        )
        self._periods[period_code] = period
        return period

    def get_period(self, period_code: str) -> AccountingPeriod:
        """Fetch registered accounting period or raise NotFoundError."""
        period = self._periods.get(period_code)
        if period is None:
            raise NotFoundError(
                "AccountingPeriod not found.", details={"period_code": period_code}
            )
        return period

    def mark_task_complete(self, period_code: str, task_name: str) -> AccountingPeriod:
        """Record completion of a close checklist verification task."""
        period = self.get_period(period_code)
        if period.status == PeriodStatus.HARD_LOCKED:
            raise ConflictError("Cannot update close checklist after HARD_LOCKED finality.")
        if task_name not in period.checklist_completed:
            raise ValidationError(f"Unknown period-close task '{task_name}'.")
        period.checklist_completed[task_name] = True
        return period

    def transition_status(
        self,
        period_code: str,
        *,
        target_status: PeriodStatus,
        actor_id: str,
        trial_balance_digest: str | None = None,
        now: datetime | None = None,
    ) -> AccountingPeriod:
        """Soft-close or hard-lock a period once all close checklist items pass."""
        period = self.get_period(period_code)
        if period.status == PeriodStatus.HARD_LOCKED:
            raise ConflictError("HARD_LOCKED fiscal period cannot be reopened or altered.")

        if target_status in {PeriodStatus.SOFT_CLOSED, PeriodStatus.HARD_LOCKED}:
            incomplete = [k for k, done in period.checklist_completed.items() if not done]
            if incomplete:
                raise ConflictError(
                    "All close checklist items must pass before closing period.",
                    details={"incomplete_tasks": incomplete},
                )

        ts = now or datetime.now(UTC)
        period.status = target_status
        period.closed_by = actor_id
        period.closed_at = ts
        if target_status == PeriodStatus.HARD_LOCKED:
            period.certification_hash = hash_request_payload(
                {
                    "cert_id": generate_reference("cert"),
                    "period": period_code,
                    "closed_by": actor_id,
                    "tb_digest": trial_balance_digest or "verified",
                }
            )
        return period

    def assert_posting_date_allowed(
        self,
        posting_date: date,
        *,
        is_closing_adjustment: bool = False,
    ) -> None:
        """Block operational or manual postings landing in closed fiscal windows."""
        for period in self._periods.values():
            if period.start_date <= posting_date <= period.end_date:
                if period.status == PeriodStatus.HARD_LOCKED:
                    raise ConflictError(
                        f"Posting date {posting_date} falls inside HARD_LOCKED period "
                        f"'{period.period_code}'."
                    )
                if period.status == PeriodStatus.SOFT_CLOSED and not is_closing_adjustment:
                    raise ConflictError(
                        f"Posting date {posting_date} blocked by SOFT_CLOSED period "
                        f"'{period.period_code}' (adjusting entries only)."
                    )
