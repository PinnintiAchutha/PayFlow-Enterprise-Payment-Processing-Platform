"""Integration tests for Payment REST endpoints (initiate, capture, cancel, idempotency)."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import MerchantStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def _create_verified_merchant_and_customer(
    db_session: Session, settings: Settings
) -> tuple[str, dict[str, str], dict[str, str]]:
    auth = AuthService(db_session, settings=settings)
    m_user, m_tokens = auth.register_user(
        RegisterRequest(
            email="pay_m@example.com",
            username="pay_m",
            password="ValidPass!2026",
            full_name="Pay Merchant",
            account_type=UserRole.MERCHANT,
        )
    )
    _, c_tokens = auth.register_user(
        RegisterRequest(
            email="pay_c@example.com",
            username="pay_c",
            password="ValidPass!2026",
            full_name="Pay Customer",
            account_type=UserRole.CUSTOMER,
        )
    )
    merchant = Merchant(
        owner_user_id=m_user.id,
        merchant_code=generate_reference("mrc"),
        business_name="FastCart",
        legal_name="FastCart Inc",
        registration_number=generate_reference("reg"),
        business_category="ecommerce",
        support_email="fastcart@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.commit()
    return (
        merchant.id,
        {"Authorization": f"Bearer {m_tokens.access_token}"},
        {"Authorization": f"Bearer {c_tokens.access_token}"},
    )


def test_payment_api_initiate_idempotency_capture_and_cancel(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Full HTTP payment lifecycle with Idempotency-Key replay, capture, and cancel."""
    merchant_id, m_headers, c_headers = _create_verified_merchant_and_customer(
        db_session, test_settings
    )

    body = {
        "merchant_id": merchant_id,
        "amount": "120.00",
        "currency": "USD",
        "auto_capture": True,
        "description": "Pro subscription",
    }
    res1 = client.post(
        "/api/v1/payments",
        json=body,
        headers={**c_headers, "Idempotency-Key": "http-idem-001"},
    )
    assert res1.status_code == 201
    p1 = res1.json()["data"]
    assert p1["status"] == "captured"

    # Replay returns same payment with header marker
    res2 = client.post(
        "/api/v1/payments",
        json=body,
        headers={**c_headers, "Idempotency-Key": "http-idem-001"},
    )
    assert res2.status_code == 201
    assert res2.headers.get("X-Idempotent-Replay") == "true"
    assert res2.json()["data"]["payment_reference"] == p1["payment_reference"]

    # Delayed auth -> capture by merchant
    auth_res = client.post(
        "/api/v1/payments",
        json={
            "merchant_id": merchant_id,
            "amount": "75.00",
            "currency": "USD",
            "auto_capture": False,
        },
        headers=c_headers,
    )
    assert auth_res.status_code == 201
    auth_id = auth_res.json()["data"]["id"]
    assert auth_res.json()["data"]["status"] == "authorized"

    cap_res = client.post(
        f"/api/v1/payments/{auth_id}/capture",
        json={},
        headers=m_headers,
    )
    assert cap_res.status_code == 200
    assert cap_res.json()["data"]["status"] == "captured"

    # Cancel uncaptured auth
    auth_res2 = client.post(
        "/api/v1/payments",
        json={"merchant_id": merchant_id, "amount": "30.00", "auto_capture": False},
        headers=c_headers,
    )
    auth2_id = auth_res2.json()["data"]["id"]
    can_res = client.post(
        f"/api/v1/payments/{auth2_id}/cancel",
        json={"reason": "Out of stock"},
        headers=m_headers,
    )
    assert can_res.status_code == 200
    assert can_res.json()["data"]["status"] == "cancelled"

    list_res = client.get("/api/v1/payments", headers=m_headers)
    assert list_res.status_code == 200
    assert list_res.json()["meta"]["total_items"] == 3
