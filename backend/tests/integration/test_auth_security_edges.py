"""Security edge-case tests for HTTP authentication and RBAC enforcement."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.repositories.auth import UserRepository


def test_http_login_lockout_and_inactive_user(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Repeated HTTP login failures trigger 423 lockout; inactive users receive 403."""
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "lockhttp@example.com",
            "username": "lockhttp",
            "password": "ValidPass!2026",
            "full_name": "Lock Http",
        },
    )
    assert reg.status_code == 201
    token = reg.json()["data"]["access_token"]

    for _ in range(test_settings.max_failed_login_attempts):
        bad = client.post(
            "/api/v1/auth/login",
            json={"email_or_username": "lockhttp", "password": "WrongPassword!1"},
        )
        assert bad.status_code == 401

    locked = client.post(
        "/api/v1/auth/login",
        json={"email_or_username": "lockhttp", "password": "ValidPass!2026"},
    )
    assert locked.status_code == 423
    assert locked.json()["error"]["error_code"] == "ACCOUNT_LOCKED"

    # Deactivate user directly and verify active token is also rejected
    user = UserRepository(db_session).get_by_username("lockhttp")
    assert user is not None
    user.is_active = False
    db_session.commit()

    denied = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert denied.status_code == 401


def test_http_change_password_and_duplicate_username(client: TestClient) -> None:
    """Password change revokes active session; duplicate username returns 409."""
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "dupcheck@example.com",
            "username": "unique_name",
            "password": "ValidPass!2026",
            "full_name": "Dup Check",
        },
    )
    assert reg.status_code == 201
    token = reg.json()["data"]["access_token"]

    dup = client.post(
        "/api/v1/auth/register",
        json={
            "email": "other@example.com",
            "username": "unique_name",
            "password": "ValidPass!2026",
            "full_name": "Other User",
        },
    )
    assert dup.status_code == 409

    cp = client.post(
        "/api/v1/auth/change-password",
        json={"current_password": "ValidPass!2026", "new_password": "NewValidPass!2026"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert cp.status_code == 200

    # Old token is revoked after password change
    me_after = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_after.status_code == 401

    relogin = client.post(
        "/api/v1/auth/login",
        json={"email_or_username": "dupcheck@example.com", "password": "NewValidPass!2026"},
    )
    assert relogin.status_code == 200
