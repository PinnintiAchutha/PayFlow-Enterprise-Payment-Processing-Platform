"""Integration tests for user profile, customer onboarding, and admin user management APIs."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import UserRole
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_user_and_customer_profile_workflow(client: TestClient) -> None:
    """Authenticated user can update profile and auto-provision/update customer preferences."""
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "custprofile@example.com",
            "username": "custprofile",
            "password": "ValidPass!2026",
            "full_name": "Original Name",
        },
    )
    token = reg.json()["data"]["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    prof = client.patch(
        "/api/v1/users/profile",
        json={"full_name": "Updated Name", "phone": "+1-555-0100"},
        headers=headers,
    )
    assert prof.status_code == 200
    assert prof.json()["data"]["full_name"] == "Updated Name"

    cust_get = client.get("/api/v1/users/customer", headers=headers)
    assert cust_get.status_code == 200
    assert cust_get.json()["data"]["customer_code"].startswith("cus_")

    cust_patch = client.patch(
        "/api/v1/users/customer",
        json={"country_code": "GB", "default_currency": "GBP", "billing_city": "London"},
        headers=headers,
    )
    assert cust_patch.status_code == 200
    assert cust_patch.json()["data"]["default_currency"] == "GBP"
    assert cust_patch.json()["data"]["billing_city"] == "London"


def test_admin_user_listing_and_deactivation(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Admins can list/search users and deactivate an account (revoking its session)."""
    cust_reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "targetuser@example.com",
            "username": "targetuser",
            "password": "ValidPass!2026",
            "full_name": "Target User",
        },
    )
    target_token = cust_reg.json()["data"]["access_token"]
    target_id = client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {target_token}"}
    ).json()["data"]["id"]

    # Non-admin cannot list users
    assert (
        client.get("/api/v1/users", headers={"Authorization": f"Bearer {target_token}"}).status_code
        == 403
    )

    auth_svc = AuthService(db_session, settings=test_settings)
    admin_user, admin_tokens = auth_svc.register_user(
        RegisterRequest(
            email="useradmin@example.com",
            username="useradmin",
            password="ValidPass!2026",
            full_name="User Admin",
        )
    )
    auth_svc.assign_role(
        target_user_id=admin_user.id, role_name=UserRole.ADMIN, actor_id=admin_user.id
    )
    admin_headers = {"Authorization": f"Bearer {admin_tokens.access_token}"}

    listed = client.get("/api/v1/users?search=target", headers=admin_headers)
    assert listed.status_code == 200
    assert listed.json()["meta"]["total_items"] == 1

    deactivated = client.patch(
        f"/api/v1/users/{target_id}/status",
        json={"is_active": False},
        headers=admin_headers,
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["data"]["is_active"] is False

    # Target user's token is now rejected
    me_after = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {target_token}"},
    )
    assert me_after.status_code == 401
