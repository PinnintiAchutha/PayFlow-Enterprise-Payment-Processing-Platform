"""Unit tests for AuditService hash-chaining, tamper detection, masking, and retention."""

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.audit.service import AuditService
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.finance_compliance import AuditLog
from app.security.passwords import hash_password


def test_audit_hash_chain_tamper_detection_and_redaction(db_session: Session) -> None:
    suffix = generate_reference("au")
    actor = User(
        email=f"au_{suffix}@example.com",
        username=f"au_{suffix}",
        password_hash=hash_password("AuditPass!2026"),
        full_name="Auditor",
        is_active=True,
        is_verified=True,
    )
    db_session.add(actor)
    db_session.flush()

    svc = AuditService(db_session)
    e1 = svc.record_event(
        action="auth.login_success",
        resource_type="user",
        resource_id=actor.id,
        actor_user_id=actor.id,
        details={"password": "never_store_plaintext", "ip": "127.0.0.1"},
    )
    e2 = svc.record_event(
        action="auth.role_assigned",
        resource_type="user",
        resource_id=actor.id,
        actor_user_id=actor.id,
        details={"role": "admin"},
    )
    assert e1.details["password"] == "***REDACTED***"
    assert e2.previous_hash == e1.entry_hash

    valid_res = svc.verify_hash_chain()
    assert valid_res.total_entries == 2
    assert valid_res.is_valid is True

    # Simulate direct database tampering of e1 details_json
    row = db_session.get(AuditLog, e1.id)
    assert row is not None
    row.details_json = '{"ip":"tampered"}'
    db_session.flush()

    tampered = svc.verify_hash_chain()
    assert tampered.is_valid is False
    assert tampered.broken_at_reference == e1.event_reference
    assert "tamper" in (tampered.reason or "")


def test_audit_retention_purge_deletes_only_expired(db_session: Session) -> None:
    svc = AuditService(db_session)
    svc.record_event(
        action="auth.login_success",
        resource_type="user",
        retention_days=-2,
    )
    svc.record_event(
        action="auth.login_success",
        resource_type="user",
        retention_days=365,
    )
    result = svc.purge_expired_logs(as_of=datetime.now(UTC) + timedelta(seconds=1), commit=False)
    assert result.purged_entries == 1
    # Remaining: active entry + audit.retention_purge entry itself
    _, total = svc.list_logs()
    assert total == 2
