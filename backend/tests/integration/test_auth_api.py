"""Integration tests for authentication, session revocation, and RBAC enforcement."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import UserRole
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_full_auth_lifecycle_via_api(client: TestClient) -> None:
    """Register, verify, query /me, list sessions, refresh, logout, and reject revoked token."""
    reg_res = client.post(
        "/api/v1/auth/register",
        json={
            "email": "jane@example.com",
            "username": "janepay",
            "password": "SecurePass!2026",
            "full_name": "Jane Customer",
            "account_type": "customer",
        },
    )
    assert reg_res.status_code == 201
    tokens = reg_res.json()["data"]
    access_token = tokens["access_token"]
    refresh_token = tokens["refresh_token"]
    verify_token = tokens["verification_token"]

    # Protected /me works
    me_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
    assert me_res.status_code == 200
    assert me_res.json()["data"]["is_verified"] is False
    assert "customer" in me_res.json()["data"]["roles"]

    # Verify account
    verify_res = client.post(
        "/api/v1/auth/verify",
        json={"verification_token": verify_token},
    )
    assert verify_res.status_code == 200
    assert verify_res.json()["data"]["is_verified"] is True

    # List sessions
    sessions_res = client.get(
        "/api/v1/auth/sessions",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert sessions_res.status_code == 200
    assert len(sessions_res.json()["data"]) == 1

    # Refresh token rotation
    ref_res = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    assert ref_res.status_code == 200
    new_access = ref_res.json()["data"]["access_token"]

    # Logout revokes the active session -> access token immediately stops working
    out_res = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {new_access}"},
    )
    assert out_res.status_code == 200

    denied_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"})
    assert denied_res.status_code == 401


def test_rbac_blocks_customer_from_admin_role_assignment(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Only users with users:write may assign roles."""
    reg_res = client.post(
        "/api/v1/auth/register",
        json={
            "email": "cust@example.com",
            "username": "custuser",
            "password": "SecurePass!2026",
            "full_name": "Customer User",
        },
    )
    cust_token = reg_res.json()["data"]["access_token"]
    me_id = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {cust_token}"}
    ).json()["data"]["id"]

    # Customer cannot assign roles
    forbidden = client.post(
        f"/api/v1/auth/users/{me_id}/roles",
        json={"role_name": "admin"},
        headers={"Authorization": f"Bearer {cust_token}"},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["error_code"] == "AUTHORIZATION_DENIED"

    # Promote an admin directly via service and verify admin can assign roles
    svc = AuthService(db_session, settings=test_settings)
    admin_user, admin_tokens = svc.register_user(
        RegisterRequest(
            email="admin_seed@example.com",
            username="admin_seed",
            password="SecurePass!2026",
            full_name="Admin Seed",
        )
    )
    svc.assign_role(target_user_id=admin_user.id, role_name=UserRole.ADMIN, actor_id=admin_user.id)

    ok_res = client.post(
        f"/api/v1/auth/users/{me_id}/roles",
        json={"role_name": "risk_analyst"},
        headers={"Authorization": f"Bearer {admin_tokens.access_token}"},
    )
    assert ok_res.status_code == 200
    assert "risk_analyst" in ok_res.json()["data"]["roles"]
