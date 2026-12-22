"""Integration tests for Security, Audit hash-chain verification, and API usage endpoints."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import UserRole
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_audit_and_api_usage_endpoints(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Auth events generate valid hash-chained audit logs, permission logs, and usage stats."""
    auth = AuthService(db_session, settings=test_settings)
    admin_user, admin_tokens = auth.register_user(
        RegisterRequest(
            email="aud_admin@example.com",
            username="aud_admin",
            password="AdminPass!2026",
            full_name="Audit Admin",
        )
    )
    auth.assign_role(
        target_user_id=admin_user.id,
        role_name=UserRole.ADMIN,
        actor_id=admin_user.id,
    )

    cust_user, cust_tokens = auth.register_user(
        RegisterRequest(
            email="aud_cust@example.com",
            username="aud_cust",
            password="CustomerPass!2026",
            full_name="Audit Customer",
        )
    )

    admin_headers = {"Authorization": f"Bearer {admin_tokens.access_token}"}
    cust_headers = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # Trigger an HTTP login event to verify live audit log & API telemetry
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email_or_username": cust_user.username, "password": "CustomerPass!2026"},
    )
    assert login_res.status_code == 200
    assert login_res.headers["X-Frame-Options"] == "DENY"

    # Customer blocked from privileged audit endpoints
    assert client.get("/api/v1/audit/logs", headers=cust_headers).status_code == 403
    assert client.get("/api/v1/audit/verify-chain", headers=cust_headers).status_code == 403

    # Customer CAN view own login history
    cust_hist = client.get("/api/v1/audit/login-history", headers=cust_headers)
    assert cust_hist.status_code == 200
    assert len(cust_hist.json()["items"]) == 1
    assert cust_hist.json()["items"][0]["action"] == "auth.login_success"

    # Admin verifies hash chain integrity
    verify_res = client.get("/api/v1/audit/verify-chain", headers=admin_headers)
    assert verify_res.status_code == 200
    assert verify_res.json()["data"]["is_valid"] is True
    assert verify_res.json()["data"]["total_entries"] >= 4

    # Permission changes endpoint captures role assignment
    perm_res = client.get("/api/v1/audit/permission-changes", headers=admin_headers)
    assert perm_res.status_code == 200
    assert len(perm_res.json()["items"]) == 1
    assert perm_res.json()["items"][0]["action"] == "auth.role_assigned"

    # Retention purge runs cleanly
    purge_res = client.post("/api/v1/audit/retention/purge", headers=admin_headers)
    assert purge_res.status_code == 200
    assert purge_res.json()["data"]["purged_entries"] == 0

    # API usage telemetry captured prior requests
    usage_res = client.get("/api/v1/audit/api-usage/summary", headers=admin_headers)
    assert usage_res.status_code == 200
    assert usage_res.json()["data"]["total_requests"] >= 5
