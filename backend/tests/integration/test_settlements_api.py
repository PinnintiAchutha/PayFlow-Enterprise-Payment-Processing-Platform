"""Integration tests for Settlement REST endpoints and end-to-end financial clearing."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import MerchantStatus, SettlementStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_settlement_api_full_lifecycle_with_payment_and_refund(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Captured payment + partial refund settle cleanly, handle failure/retry, and balance."""
    auth = AuthService(db_session, settings=test_settings)

    fin_user, fin_tokens = auth.register_user(
        RegisterRequest(
            email="stl_finance@example.com",
            username="stl_finance",
            password="FinancePass!2026",
            full_name="Finance Operator",
        )
    )
    auth.assign_role(
        target_user_id=fin_user.id,
        role_name=UserRole.FINANCE_OPERATOR,
        actor_id=fin_user.id,
    )

    merch_owner, merch_tokens = auth.register_user(
        RegisterRequest(
            email="stl_merch@example.com",
            username="stl_merch",
            password="MerchantPass!2026",
            full_name="Merchant Owner",
        )
    )
    auth.assign_role(
        target_user_id=merch_owner.id,
        role_name=UserRole.MERCHANT,
        actor_id=fin_user.id,
    )

    _, cust_tokens = auth.register_user(
        RegisterRequest(
            email="stl_cust@example.com",
            username="stl_cust",
            password="CustomerPass!2026",
            full_name="Customer User",
        )
    )

    merchant = Merchant(
        owner_user_id=merch_owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Settled Shop",
        legal_name="Settled Shop LLC",
        registration_number=f"REG-{generate_reference('rg')}",
        business_category="retail",
        support_email="shop@example.com",
        status=MerchantStatus.VERIFIED.value,
        simulated_payout_account="SIM-BANK-001",
    )
    db_session.add(merchant)
    db_session.commit()

    fin_headers = {"Authorization": f"Bearer {fin_tokens.access_token}"}
    merch_headers = {"Authorization": f"Bearer {merch_tokens.access_token}"}
    cust_headers = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # 1. Customer captures a $200.00 payment
    pay_res = client.post(
        "/api/v1/payments",
        json={
            "merchant_id": merchant.id,
            "amount": "200.00",
            "currency": "USD",
            "payment_method": "simulated_card",
            "simulated_token": "tok_visa_4242",
        },
        headers=cust_headers,
    )
    assert pay_res.status_code == 201
    pay_data = pay_res.json()["data"]
    payment_id = pay_data["id"]

    # 2. Merchant issues a $30.00 partial refund
    ref_res = client.post(
        "/api/v1/refunds",
        json={
            "payment_id": payment_id,
            "amount": "30.00",
            "reason": "Partial return on order",
        },
        headers=merch_headers,
    )
    assert ref_res.status_code == 201

    # Customer cannot view settlements
    assert client.get("/api/v1/settlements", headers=cust_headers).status_code == 403

    # 3. Finance operator schedules settlement batch
    sched_res = client.post(
        "/api/v1/settlements/schedule",
        json={"merchant_id": merchant.id, "currency": "USD"},
        headers=fin_headers,
    )
    assert sched_res.status_code == 201
    stl_data = sched_res.json()["data"]
    settlement_id = stl_data["id"]
    assert stl_data["status"] == SettlementStatus.SCHEDULED.value
    # Gross 200.00, fee (200 * 0.025 + 0.30 = 5.30), refund 30.00 => net = 164.70
    assert Decimal(stl_data["gross_amount"]) == Decimal("200.00")
    assert Decimal(stl_data["fee_amount"]) == Decimal("5.30")
    assert Decimal(stl_data["refund_deductions"]) == Decimal("30.00")
    assert Decimal(stl_data["net_payout_amount"]) == Decimal("164.70")
    assert len(stl_data["items"]) == 2

    # 4. Merchant can read own settlement detail & summary
    merch_detail = client.get(f"/api/v1/settlements/{settlement_id}", headers=merch_headers)
    assert merch_detail.status_code == 200

    # 5. Simulated payout failure -> retry -> settled
    fail_res = client.post(
        f"/api/v1/settlements/{settlement_id}/execute",
        json={"simulate_outcome": "fail", "failure_reason": "Simulated ACH timeout"},
        headers=fin_headers,
    )
    assert fail_res.status_code == 200
    assert fail_res.json()["data"]["status"] == SettlementStatus.FAILED.value
    assert fail_res.json()["data"]["retry_count"] == 1

    retry_res = client.post(
        f"/api/v1/settlements/{settlement_id}/retry",
        json={"simulate_outcome": "success"},
        headers=fin_headers,
    )
    assert retry_res.status_code == 200
    assert retry_res.json()["data"]["status"] == SettlementStatus.SETTLED.value
    assert retry_res.json()["data"]["payout_reference"] is not None

    # 6. Summary + Trial balance remain balanced
    sum_res = client.get("/api/v1/settlements/summary", headers=merch_headers)
    assert sum_res.status_code == 200
    assert sum_res.json()["data"]["settled_batches"] == 1
    assert Decimal(sum_res.json()["data"]["total_net_payouts"]) == Decimal("164.70")

    tb_res = client.get("/api/v1/ledger/trial-balance?currency=USD", headers=fin_headers)
    assert tb_res.status_code == 200
    assert tb_res.json()["data"]["is_balanced"] is True
