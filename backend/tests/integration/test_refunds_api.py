"""Integration tests for Refund REST endpoints, approval workflow, and reporting."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import MerchantStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_refund_lifecycle_partial_approval_and_report_api(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Full HTTP refund workflow across customer request, finance approval, and report."""
    auth = AuthService(db_session, settings=test_settings)
    m_user, m_tokens = auth.register_user(
        RegisterRequest(
            email="rfapi_m@example.com",
            username="rfapi_m",
            password="ValidPass!2026",
            full_name="RF Merchant",
            account_type=UserRole.MERCHANT,
        )
    )
    _, c_tokens = auth.register_user(
        RegisterRequest(
            email="rfapi_c@example.com",
            username="rfapi_c",
            password="ValidPass!2026",
            full_name="RF Customer",
        )
    )
    f_user, f_tokens = auth.register_user(
        RegisterRequest(
            email="rfapi_f@example.com",
            username="rfapi_f",
            password="ValidPass!2026",
            full_name="Finance Ops",
        )
    )
    auth.assign_role(
        target_user_id=f_user.id, role_name=UserRole.FINANCE_OPERATOR, actor_id=f_user.id
    )

    merchant = Merchant(
        owner_user_id=m_user.id,
        merchant_code=generate_reference("mrc"),
        business_name="RefundAPI Store",
        legal_name="RefundAPI Store Inc",
        registration_number=generate_reference("reg"),
        business_category="retail",
        support_email="rfapi@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.commit()

    m_headers = {"Authorization": f"Bearer {m_tokens.access_token}"}
    c_headers = {"Authorization": f"Bearer {c_tokens.access_token}"}
    f_headers = {"Authorization": f"Bearer {f_tokens.access_token}"}

    pay_res = client.post(
        "/api/v1/payments",
        json={"merchant_id": merchant.id, "amount": "150.00", "currency": "USD"},
        headers=c_headers,
    )
    payment_id = pay_res.json()["data"]["id"]

    # Customer requests partial $50 refund -> stays requested
    req_res = client.post(
        "/api/v1/refunds",
        json={"payment_id": payment_id, "amount": "50.00", "reason": "Wrong color"},
        headers=c_headers,
    )
    assert req_res.status_code == 201
    refund_id = req_res.json()["data"]["id"]
    assert req_res.json()["data"]["status"] == "requested"

    # Finance operator approves
    app_res = client.post(
        f"/api/v1/refunds/{refund_id}/review",
        json={"decision": "approve", "notes": "Approved per return policy"},
        headers=f_headers,
    )
    assert app_res.status_code == 200
    assert app_res.json()["data"]["status"] == "completed"

    # Over-refund $120 exceeds remaining $100 -> 400 LIMIT_EXCEEDED
    over_res = client.post(
        "/api/v1/refunds",
        json={"payment_id": payment_id, "amount": "120.00", "reason": "Too high"},
        headers=m_headers,
    )
    assert over_res.status_code == 400
    assert over_res.json()["error"]["error_code"] == "LIMIT_EXCEEDED"

    # Merchant refunds remaining $100 in full
    rem_res = client.post(
        "/api/v1/refunds",
        json={"payment_id": payment_id, "reason": "Full remainder refund"},
        headers=m_headers,
    )
    assert rem_res.status_code == 201
    assert rem_res.json()["data"]["amount"] == "100.0000"
    assert rem_res.json()["data"]["status"] == "completed"

    rep_res = client.get("/api/v1/refunds/report", headers=m_headers)
    assert rep_res.status_code == 200
    assert rep_res.json()["data"]["completed_refunds"] == 2
    assert rep_res.json()["data"]["total_refunded_amount"] == "150.0000"
