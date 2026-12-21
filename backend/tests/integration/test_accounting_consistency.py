"""Integration test verifying end-to-end double-entry accounting across payments and refunds."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import MerchantStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_payment_and_refund_maintain_balanced_trial_balance(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Captured payments and partial refunds auto-post balanced double-entry journals."""
    auth = AuthService(db_session, settings=test_settings)
    m_user, m_tokens = auth.register_user(
        RegisterRequest(
            email="acct_m@example.com",
            username="acct_m",
            password="ValidPass!2026",
            full_name="Acct Merchant",
            account_type=UserRole.MERCHANT,
        )
    )
    _, c_tokens = auth.register_user(
        RegisterRequest(
            email="acct_c@example.com",
            username="acct_c",
            password="ValidPass!2026",
            full_name="Acct Customer",
        )
    )
    aud_u, aud_tokens = auth.register_user(
        RegisterRequest(
            email="acct_aud@example.com",
            username="acct_aud",
            password="ValidPass!2026",
            full_name="Auditor",
        )
    )
    auth.assign_role(target_user_id=aud_u.id, role_name=UserRole.AUDITOR, actor_id=aud_u.id)

    merchant = Merchant(
        owner_user_id=m_user.id,
        merchant_code=generate_reference("mrc"),
        business_name="LedgerSync Co",
        legal_name="LedgerSync Co Inc",
        registration_number=generate_reference("reg"),
        business_category="saas",
        support_email="acct@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.commit()

    m_headers = {"Authorization": f"Bearer {m_tokens.access_token}"}
    c_headers = {"Authorization": f"Bearer {c_tokens.access_token}"}
    aud_headers = {"Authorization": f"Bearer {aud_tokens.access_token}"}

    # Payment $100.00 -> fee $2.80, net $97.20
    pay = client.post(
        "/api/v1/payments",
        json={"merchant_id": merchant.id, "amount": "100.00", "currency": "USD"},
        headers=c_headers,
    )
    assert pay.status_code == 201
    payment_id = pay.json()["data"]["id"]

    # Partial refund $25.00
    ref = client.post(
        "/api/v1/refunds",
        json={"payment_id": payment_id, "amount": "25.00", "reason": "Partial adjustment"},
        headers=m_headers,
    )
    assert ref.status_code == 201

    tb_res = client.get("/api/v1/ledger/trial-balance?currency=USD", headers=aud_headers)
    assert tb_res.status_code == 200
    tb = tb_res.json()["data"]
    assert tb["is_balanced"] is True
    assert tb["total_debits"] == "125.0000"
    assert tb["total_credits"] == "125.0000"

    by_code = {a["account_code"]: a["net_balance"] for a in tb["accounts"]}
    assert by_code["ASSET_PLATFORM_CLEARING_USD"] == "75.0000"
    assert by_code["LIAB_MERCHANT_PAYABLES_USD"] == "72.2000"
    assert by_code["REV_PLATFORM_FEES_USD"] == "2.8000"
