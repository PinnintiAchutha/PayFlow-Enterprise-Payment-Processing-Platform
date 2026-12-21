"""Integration edge-case tests for payment idempotency, isolation, and gateway failures."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import MerchantStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_payment_idempotency_conflict_and_cross_customer_isolation(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Reusing Idempotency-Key with altered payload returns 409; customers cannot read others."""
    auth = AuthService(db_session, settings=test_settings)
    m_user, _ = auth.register_user(
        RegisterRequest(
            email="edge_m@example.com",
            username="edge_m",
            password="ValidPass!2026",
            full_name="Edge Merchant",
            account_type=UserRole.MERCHANT,
        )
    )
    _, c1_tokens = auth.register_user(
        RegisterRequest(
            email="edge_c1@example.com",
            username="edge_c1",
            password="ValidPass!2026",
            full_name="Customer One",
        )
    )
    _, c2_tokens = auth.register_user(
        RegisterRequest(
            email="edge_c2@example.com",
            username="edge_c2",
            password="ValidPass!2026",
            full_name="Customer Two",
        )
    )
    merchant = Merchant(
        owner_user_id=m_user.id,
        merchant_code=generate_reference("mrc"),
        business_name="EdgeStore",
        legal_name="EdgeStore LLC",
        registration_number=generate_reference("reg"),
        business_category="retail",
        support_email="edge@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.commit()

    c1_headers = {"Authorization": f"Bearer {c1_tokens.access_token}"}
    c2_headers = {"Authorization": f"Bearer {c2_tokens.access_token}"}

    ok_res = client.post(
        "/api/v1/payments",
        json={"merchant_id": merchant.id, "amount": "55.00", "currency": "USD"},
        headers={**c1_headers, "Idempotency-Key": "edge-key-1"},
    )
    assert ok_res.status_code == 201
    payment_id = ok_res.json()["data"]["id"]

    # Reuse same key with different amount -> 409 IDEMPOTENCY_CONFLICT
    conflict_res = client.post(
        "/api/v1/payments",
        json={"merchant_id": merchant.id, "amount": "95.00", "currency": "USD"},
        headers={**c1_headers, "Idempotency-Key": "edge-key-1"},
    )
    assert conflict_res.status_code == 409
    assert conflict_res.json()["error"]["error_code"] == "IDEMPOTENCY_CONFLICT"

    # Raw float JSON rejected cleanly by schema validator
    float_res = client.post(
        "/api/v1/payments",
        json={"merchant_id": merchant.id, "amount": 12.34, "currency": "USD"},
        headers=c1_headers,
    )
    assert float_res.status_code == 422

    # Customer 2 cannot read Customer 1's payment
    denied = client.get(f"/api/v1/payments/{payment_id}", headers=c2_headers)
    assert denied.status_code == 403

    # Gateway decline via token records failed payment cleanly
    dec_res = client.post(
        "/api/v1/payments",
        json={
            "merchant_id": merchant.id,
            "amount": "20.00",
            "simulated_token": "tok_sim_insufficient",
        },
        headers=c1_headers,
    )
    assert dec_res.status_code == 201
    assert dec_res.json()["data"]["status"] == "failed"
    assert dec_res.json()["data"]["failure_code"] == "SIM_INSUFFICIENT_FUNDS"
