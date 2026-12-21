"""Integration tests for merchant registration, search, and KYC verification APIs."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import UserRole
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_merchant_onboarding_and_kyc_api_flow(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Merchant registers, updates profile, submits KYC, and admin approves."""
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "merchant_api@example.com",
            "username": "merchant_api",
            "password": "ValidPass!2026",
            "full_name": "Merchant Owner",
            "account_type": "merchant",
        },
    )
    assert reg.status_code == 201
    m_headers = {"Authorization": f"Bearer {reg.json()['data']['access_token']}"}

    create_res = client.post(
        "/api/v1/merchants",
        json={
            "business_name": "Apex Checkout",
            "legal_name": "Apex Checkout Corp",
            "registration_number": "EIN-889900",
            "business_category": "ecommerce",
            "support_email": "help@example.com",
            "simulated_payout_account": "SIM-PAYOUT-123456",
        },
        headers=m_headers,
    )
    assert create_res.status_code == 201
    merchant_id = create_res.json()["data"]["id"]
    assert create_res.json()["data"]["simulated_payout_account_masked"] == "*************3456"

    # Update merchant
    patch_res = client.patch(
        f"/api/v1/merchants/{merchant_id}",
        json={"settlement_schedule": "weekly"},
        headers=m_headers,
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["data"]["settlement_schedule"] == "weekly"

    # Submit verification
    sub_res = client.post(
        f"/api/v1/merchants/{merchant_id}/verification/submit",
        json={"notes": "All docs attached"},
        headers=m_headers,
    )
    assert sub_res.status_code == 200
    assert sub_res.json()["data"]["status"] == "under_review"

    # Merchant cannot self-approve
    self_approve = client.post(
        f"/api/v1/merchants/{merchant_id}/verification/review",
        json={"decision": "approve"},
        headers=m_headers,
    )
    assert self_approve.status_code == 403

    # Admin verifies
    auth_svc = AuthService(db_session, settings=test_settings)
    admin_u, admin_tokens = auth_svc.register_user(
        RegisterRequest(
            email="kyc_admin@example.com",
            username="kyc_admin",
            password="ValidPass!2026",
            full_name="KYC Admin",
        )
    )
    auth_svc.assign_role(
        target_user_id=admin_u.id, role_name=UserRole.ADMIN, actor_id=admin_u.id
    )
    admin_headers = {"Authorization": f"Bearer {admin_tokens.access_token}"}

    approve_res = client.post(
        f"/api/v1/merchants/{merchant_id}/verification/review",
        json={"decision": "approve", "notes": "KYC approved", "custom_fee_rate": "0.0200"},
        headers=admin_headers,
    )
    assert approve_res.status_code == 200
    assert approve_res.json()["data"]["status"] == "verified"

    reviews_res = client.get(
        f"/api/v1/merchants/{merchant_id}/verification/reviews",
        headers=m_headers,
    )
    assert reviews_res.status_code == 200
    assert len(reviews_res.json()["data"]) == 2

    search_res = client.get("/api/v1/merchants?status=verified&query=Apex", headers=admin_headers)
    assert search_res.status_code == 200
    assert search_res.json()["meta"]["total_items"] == 1
