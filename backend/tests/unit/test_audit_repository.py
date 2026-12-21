"""Unit tests for AuditLogRepository and APIUsageLogRepository."""

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.identifiers import generate_reference
from app.models.finance_compliance import APIUsageLog, AuditLog
from app.repositories.audit import APIUsageLogRepository, AuditLogRepository


def test_audit_and_api_usage_repositories(db_session: Session) -> None:
    audit_repo = AuditLogRepository(db_session)
    now = datetime.now(UTC)

    expired = AuditLog(
        event_reference=generate_reference("aud"),
        action="auth.login_success",
        resource_type="user",
        previous_hash="0" * 64,
        entry_hash="a" * 64,
        retention_until=now - timedelta(days=1),
        created_at=now - timedelta(days=10),
    )
    active = AuditLog(
        event_reference=generate_reference("aud"),
        action="auth.role_assigned",
        resource_type="user",
        previous_hash="a" * 64,
        entry_hash="b" * 64,
        retention_until=now + timedelta(days=365),
        created_at=now,
    )
    audit_repo.create(expired)
    audit_repo.create(active)

    latest = audit_repo.get_latest_entry()
    assert latest is not None
    assert latest.event_reference == active.event_reference

    perm_logs, total = audit_repo.search_logs(actions=("auth.role_assigned",))
    assert total == 1
    assert perm_logs[0].id == active.id

    purged = audit_repo.purge_expired(as_of=now)
    assert purged == 1
    assert audit_repo.count() == 1

    usage_repo = APIUsageLogRepository(db_session)
    usage_repo.create(
        APIUsageLog(method="GET", path="/api/v1/payments", status_code=200, latency_ms=12)
    )
    usage_repo.create(
        APIUsageLog(method="POST", path="/api/v1/payments", status_code=422, latency_ms=28)
    )
    summary = usage_repo.summarize_usage()
    assert summary["total_requests"] == 2
    assert summary["error_requests"] == 1
    assert summary["average_latency_ms"] == 20.0
