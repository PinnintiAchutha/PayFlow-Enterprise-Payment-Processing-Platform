"""Automated recurring analytics report scheduling, cadence calculation, and digest runner."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy.orm import Session

from app.analytics.service import AnalyticsService
from app.core.constants import UserRole
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference


class ReportCadence(StrEnum):
    """Supported scheduled analytics export frequencies."""

    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class ExportFormat(StrEnum):
    """Supported digest attachment formats."""

    PDF = "pdf"
    CSV = "csv"


@dataclass
class ScheduledReportJob:
    """Registered scheduled report subscription managed by ScheduledReportRunner."""

    schedule_reference: str
    owner_user_id: str
    merchant_id: str | None
    cadence: ReportCadence
    export_format: ExportFormat
    is_active: bool
    next_run_at: datetime
    last_run_at: datetime | None = None
    run_count: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, slots=True)
class GeneratedReportDigest:
    """Packaged report artifact produced when a scheduled job fires."""

    digest_reference: str
    schedule_reference: str
    filename: str
    media_type: str
    content_bytes: bytes
    generated_at: datetime


def compute_next_run(current: datetime, cadence: ReportCadence) -> datetime:
    """Compute the next UTC execution timestamp for a report schedule."""
    base = current if current.tzinfo is not None else current.replace(tzinfo=UTC)
    if cadence == ReportCadence.DAILY:
        return base + timedelta(days=1)
    if cadence == ReportCadence.WEEKLY:
        return base + timedelta(days=7)
    return base + timedelta(days=30)


class ScheduledReportScheduler:
    """Manages recurring daily/weekly/monthly analytics schedules and digest generation."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.analytics = AnalyticsService(session)
        self._schedules: dict[str, ScheduledReportJob] = {}
        self._history: list[GeneratedReportDigest] = []

    def create_schedule(
        self,
        *,
        owner_user_id: str,
        merchant_id: str | None,
        cadence: ReportCadence,
        export_format: ExportFormat,
        first_run_at: datetime | None = None,
    ) -> ScheduledReportJob:
        """Create a recurring analytics report schedule."""
        now = datetime.now(UTC)
        next_run = first_run_at or compute_next_run(now, cadence)
        if next_run.tzinfo is None:
            next_run = next_run.replace(tzinfo=UTC)

        job = ScheduledReportJob(
            schedule_reference=generate_reference("rsch"),
            owner_user_id=owner_user_id,
            merchant_id=merchant_id,
            cadence=cadence,
            export_format=export_format,
            is_active=True,
            next_run_at=next_run,
            created_at=now,
        )
        self._schedules[job.schedule_reference] = job
        return job

    def get_schedule(self, schedule_reference: str) -> ScheduledReportJob:
        """Fetch schedule by reference or raise NotFoundError."""
        job = self._schedules.get(schedule_reference)
        if job is None:
            raise NotFoundError(
                "ScheduledReportJob not found.",
                details={"schedule_reference": schedule_reference},
            )
        return job

    def pause_schedule(self, schedule_reference: str) -> ScheduledReportJob:
        """Pause an active scheduled report without deleting its history."""
        job = self.get_schedule(schedule_reference)
        if not job.is_active:
            raise ConflictError("Scheduled report is already paused.")
        job.is_active = False
        return job

    def run_due_schedules(
        self,
        *,
        as_of: datetime | None = None,
    ) -> list[GeneratedReportDigest]:
        """Generate PDF/CSV digests for every active schedule due on or before ``as_of``."""
        cutoff = as_of or datetime.now(UTC)
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=UTC)

        digests: list[GeneratedReportDigest] = []
        privileged_roles = frozenset({UserRole.ADMIN.value})

        for job in self._schedules.values():
            if not job.is_active or job.next_run_at > cutoff:
                continue

            window_days = {
                ReportCadence.DAILY: 1,
                ReportCadence.WEEKLY: 7,
                ReportCadence.MONTHLY: 30,
            }[job.cadence]
            date_to = cutoff.date()
            date_from = date_to - timedelta(days=window_days)

            content, media_type, filename = self.analytics.export_summary(
                export_format=job.export_format.value,  # type: ignore[arg-type]
                actor_id=job.owner_user_id,
                actor_roles=privileged_roles,
                date_from=date_from,
                date_to=date_to,
                merchant_id=job.merchant_id,
            )
            if not content:
                raise ValidationError("Generated digest payload was unexpectedly empty.")

            digest = GeneratedReportDigest(
                digest_reference=generate_reference("rdg"),
                schedule_reference=job.schedule_reference,
                filename=filename,
                media_type=media_type,
                content_bytes=content,
                generated_at=cutoff,
            )
            job.last_run_at = cutoff
            job.next_run_at = compute_next_run(cutoff, job.cadence)
            job.run_count += 1
            self._history.append(digest)
            digests.append(digest)

        return digests

    def list_history(self, *, schedule_reference: str | None = None) -> list[GeneratedReportDigest]:
        """Return generated report digest metadata history."""
        if schedule_reference is None:
            return list(self._history)
        return [d for d in self._history if d.schedule_reference == schedule_reference]
