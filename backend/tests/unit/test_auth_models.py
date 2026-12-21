"""Unit tests for authentication, RBAC, and session ORM models and schemas."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auth import Permission, Role, RolePermission, User, UserRoleAssignment, UserSession
from app.schemas.auth import RegisterRequest


def test_user_and_rbac_model_relationships(db_session: Session) -> None:
    """Roles, permissions, users, and sessions persist with normalized foreign keys."""
    role = Role(name="customer", description="Standard customer account")
    perm = Permission(code="payments:initiate", module="payments", description="Initiate payments")
    db_session.add_all([role, perm])
    db_session.flush()

    rp = RolePermission(role_id=role.id, permission_id=perm.id)
    user = User(
        email="alice@payflow.test",
        username="alice",
        password_hash="$2b$12$fakehashplaceholdervalue1234567890",
        full_name="Alice Example",
    )
    db_session.add_all([rp, user])
    db_session.flush()

    assignment = UserRoleAssignment(user_id=user.id, role_id=role.id)
    session_row = UserSession(
        user_id=user.id,
        refresh_jti="jti-abc-123",
        ip_address="127.0.0.1",
        expires_at=datetime.now(UTC) + timedelta(days=7),
    )
    db_session.add_all([assignment, session_row])
    db_session.commit()

    db_session.refresh(user)
    assert len(user.role_assignments) == 1
    assert user.role_assignments[0].role.name == "customer"
    assert len(user.sessions) == 1
    assert user.sessions[0].is_revoked is False


def test_user_email_uniqueness_enforced(db_session: Session) -> None:
    """Duplicate user emails must raise IntegrityError at the database level."""
    u1 = User(
        email="dup@payflow.test",
        username="dup1",
        password_hash="hash1",
        full_name="User One",
    )
    u2 = User(
        email="dup@payflow.test",
        username="dup2",
        password_hash="hash2",
        full_name="User Two",
    )
    db_session.add(u1)
    db_session.commit()
    db_session.add(u2)
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_user_lockout_helper_and_register_schema() -> None:
    """User.is_locked evaluates lockout timestamps cleanly."""
    future = datetime.now(UTC) + timedelta(minutes=10)
    past = datetime.now(UTC) - timedelta(minutes=10)
    user = User(
        email="lock@payflow.test",
        username="locked",
        password_hash="hash",
        full_name="Locked User",
        locked_until=future,
    )
    assert user.is_locked() is True
    user.locked_until = past
    assert user.is_locked() is False

    req = RegisterRequest(
        email="new@example.com",
        username="new_user",
        password="ValidPass!2026",
        full_name="New User",
    )
    assert req.username == "new_user"
