"""Repositories for hash-chained AuditLog and APIUsageLog telemetry records."""

from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.finance_compliance import APIUsageLog, AuditLog
from app.repositories.base import BaseRepository


class AuditLogRepository(BaseRepository[AuditLog]):
    """Data access layer for tamper-evident security & compliance audit logs."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, AuditLog)

    def get_latest_entry(self) -> AuditLog | None:
        """Return the most recently written AuditLog entry for hash chaining."""
        stmt = select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(1)
        return self.session.execute(stmt).scalar_one_or_none()

    def list_chronological(self) -> list[AuditLog]:
        """Return all audit entries in append order for hash-chain verification."""
        stmt = select(AuditLog).order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        return list(self.session.execute(stmt).scalars().all())

    def search_logs(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        actor_user_id: str | None = None,
        action: str | None = None,
        actions: tuple[str, ...] | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
    ) -> tuple[list[AuditLog], int]:
        """Filter audit log events by actor, action, or resource."""
        filters: list[object] = []
        if actor_user_id is not None:
            filters.append(AuditLog.actor_user_id == actor_user_id)
        if action is not None:
            filters.append(AuditLog.action == action)
        if actions is not None:
            filters.append(AuditLog.action.in_(actions))
        if resource_type is not None:
            filters.append(AuditLog.resource_type == resource_type)
        if resource_id is not None:
            filters.append(AuditLog.resource_id == resource_id)

        return self.list_paginated(
            offset=offset,
            limit=limit,
            filters=filters,
            order_by=AuditLog.created_at.desc(),
        )

    def purge_expired(self, *, as_of: datetime | None = None) -> int:
        """Delete audit entries whose retention_until timestamp has passed."""
        cutoff = as_of or datetime.now(UTC)
        stmt = (
            delete(AuditLog)
            .where(
                AuditLog.retention_until.is_not(None),
                AuditLog.retention_until < cutoff,
            )
            .execution_options(synchronize_session="fetch")
        )
        res = self.session.execute(stmt)
        self.session.flush()
        return int(res.rowcount or 0)


class APIUsageLogRepository(BaseRepository[APIUsageLog]):
    """Data access layer for API endpoint request/latency telemetry logs."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, APIUsageLog)

    def list_usage(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        user_id: str | None = None,
        method: str | None = None,
        path_prefix: str | None = None,
        min_status: int | None = None,
    ) -> tuple[list[APIUsageLog], int]:
        """List API usage logs filtered by caller, HTTP method, path, or status code."""
        filters: list[object] = []
        if user_id is not None:
            filters.append(APIUsageLog.user_id == user_id)
        if method is not None:
            filters.append(APIUsageLog.method == method.upper())
        if path_prefix is not None:
            filters.append(APIUsageLog.path.startswith(path_prefix))
        if min_status is not None:
            filters.append(APIUsageLog.status_code >= min_status)

        return self.list_paginated(
            offset=offset,
            limit=limit,
            filters=filters,
            order_by=APIUsageLog.created_at.desc(),
        )

    def summarize_usage(self) -> dict[str, object]:
        """Compute request totals, error counts, and average latency."""
        total_req, avg_latency = self.session.execute(
            select(
                func.count(),
                func.coalesce(func.avg(APIUsageLog.latency_ms), 0),
            ).select_from(APIUsageLog)
        ).one()
        error_count = int(
            self.session.execute(
                select(func.count())
                .select_from(APIUsageLog)
                .where(APIUsageLog.status_code >= 400)
            ).scalar_one()
        )
        return {
            "total_requests": int(total_req or 0),
            "error_requests": error_count,
            "average_latency_ms": round(float(avg_latency or 0.0), 2),
        }
