"""Integration tests for Transaction search, summary, status update, and CSV/JSON exports."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import MerchantStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_transaction_search_summary_and_exports_api(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Payments automatically generate queryable, exportable transactions."""
    auth = AuthService(db_session, settings=test_settings)
    m_user, m_tokens = auth.register_user(
        RegisterRequest(
            email="tx_m@example.com",
            username="tx_m",
            password="ValidPass!2026",
            full_name="TX Merchant",
            account_type=UserRole.MERCHANT,
        )
    )
    _, c_tokens = auth.register_user(
        RegisterRequest(
            email="tx_c@example.com",
            username="tx_c",
            password="ValidPass!2026",
            full_name="TX Customer",
        )
    )
    merchant = Merchant(
        owner_user_id=m_user.id,
        merchant_code=generate_reference("mrc"),
        business_name="TX Shop",
        legal_name="TX Shop LLC",
        registration_number=generate_reference("reg"),
        business_category="retail",
        support_email="tx@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.commit()

    m_headers = {"Authorization": f"Bearer {m_tokens.access_token}"}
    c_headers = {"Authorization": f"Bearer {c_tokens.access_token}"}

    # Process one successful and one failed payment
    assert (
        client.post(
            "/api/v1/payments",
            json={"merchant_id": merchant.id, "amount": "100.00", "currency": "USD"},
            headers=c_headers,
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/payments",
            json={
                "merchant_id": merchant.id,
                "amount": "40.00",
                "simulate_outcome": "decline",
            },
            headers=c_headers,
        ).status_code
        == 201
    )

    # Filter completed transactions
    list_res = client.get("/api/v1/transactions?status=completed", headers=m_headers)
    assert list_res.status_code == 200
    assert list_res.json()["meta"]["total_items"] == 1

    # Summary endpoint
    sum_res = client.get("/api/v1/transactions/summary", headers=m_headers)
    assert sum_res.status_code == 200
    assert sum_res.json()["data"]["total_count"] == 2
    assert sum_res.json()["data"]["completed_count"] == 1
    assert sum_res.json()["data"]["failed_count"] == 1

    # CSV and JSON exports
    csv_res = client.get("/api/v1/transactions/export?format=csv", headers=m_headers)
    assert csv_res.status_code == 200
    assert "transaction_reference" in csv_res.text

    json_res = client.get("/api/v1/transactions/export?format=json", headers=m_headers)
    assert json_res.status_code == 200
    assert json_res.json()["count"] == 2

    # Customer lacks transactions:export permission
    denied_export = client.get("/api/v1/transactions/export?format=csv", headers=c_headers)
    assert denied_export.status_code == 403
