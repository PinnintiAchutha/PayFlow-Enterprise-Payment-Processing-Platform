"""End-to-end enterprise business journeys uniting every PayFlow module."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.v1.disputes import reset_disputes_for_tests
from app.core.config import Settings
from app.core.constants import (
    Currency,
    MerchantStatus,
    PaymentMethod,
    ReconciliationStatus,
    SettlementStatus,
    UserRole,
)
from app.core.seeder import EnterpriseSeeder
from app.notifications.webhook_dispatcher import WebhookPayloadSigner
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_full_enterprise_saas_merchant_settlement_recon_and_gaap_journey(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Walk full enterprise lifecycle from KYB compliance through GAAP Balance Sheet & Ops."""
    reset_disputes_for_tests()
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    # 1. Provision actors: Admin, Risk Analyst, Finance Operator, Merchant Owner, Customer
    admin, admin_tok = auth.register_user(
        RegisterRequest(
            email="e2e_admin@example.com",
            username="e2e_admin",
            password="AdminPass!2026",
            full_name="E2E Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    risk, risk_tok = auth.register_user(
        RegisterRequest(
            email="e2e_risk@example.com",
            username="e2e_risk",
            password="RiskPass!2026",
            full_name="E2E Risk",
        )
    )
    auth.assign_role(target_user_id=risk.id, role_name=UserRole.RISK_ANALYST, actor_id=admin.id)

    fin, fin_tok = auth.register_user(
        RegisterRequest(
            email="e2e_fin@example.com",
            username="e2e_fin",
            password="FinPass!2026",
            full_name="E2E Finance",
        )
    )
    auth.assign_role(target_user_id=fin.id, role_name=UserRole.FINANCE_OPERATOR, actor_id=admin.id)

    # Register merchant via HTTP API & verify email via verification token
    merch_reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "e2e_merch@example.com",
            "username": "e2e_merch",
            "password": "MerchPass!2026",
            "full_name": "E2E Merchant Owner",
            "account_type": "merchant",
        },
    )
    assert merch_reg.status_code == 201
    m_tokens = merch_reg.json()["data"]
    merch_hdr = {"Authorization": f"Bearer {m_tokens['access_token']}"}
    verify_res = client.post(
        "/api/v1/auth/verify",
        json={"verification_token": m_tokens["verification_token"]},
    )
    assert verify_res.status_code == 200
    assert verify_res.json()["data"]["is_verified"] is True

    # Register buyer via HTTP API
    cust_reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "e2e_buyer@example.com",
            "username": "e2e_buyer",
            "password": "BuyerPass!2026",
            "full_name": "E2E Enterprise Buyer",
            "account_type": "customer",
        },
    )
    assert cust_reg.status_code == 201
    cust_hdr = {"Authorization": f"Bearer {cust_reg.json()['data']['access_token']}"}

    admin_hdr = {"Authorization": f"Bearer {admin_tok.access_token}"}
    risk_hdr = {"Authorization": f"Bearer {risk_tok.access_token}"}
    fin_hdr = {"Authorization": f"Bearer {fin_tok.access_token}"}

    # 2. Compliance KYC/AML pre-screening + Merchant registration + verification workflow
    screen_res = client.post(
        "/api/v1/merchants/compliance-screen",
        headers=admin_hdr,
        json={
            "legal_name": "CloudPulse Telemetry Corp",
            "country_code": "US",
            "beneficial_owners": [
                {
                    "full_name": "Elena Rostova",
                    "ownership_percent": "75.00",
                    "country_code": "US",
                    "is_pep": False,
                }
            ],
        },
    )
    assert screen_res.status_code == 200
    assert screen_res.json()["data"]["decision"] == "clear"

    m_create = client.post(
        "/api/v1/merchants",
        headers=merch_hdr,
        json={
            "business_name": "CloudPulse Analytics",
            "legal_name": "CloudPulse Telemetry Corp",
            "registration_number": "REG-E2E-7701",
            "business_category": "saas",
            "support_email": "support@cloudpulse.example.com",
            "country_code": "US",
            "settlement_currency": "USD",
            "settlement_schedule": "daily",
        },
    )
    assert m_create.status_code == 201
    merchant_id = m_create.json()["data"]["id"]

    assert (
        client.post(
            f"/api/v1/merchants/{merchant_id}/verification/submit",
            headers=merch_hdr,
            json={"notes": "KYB incorporation packet uploaded", "documents_confirmed": True},
        ).status_code
        == 200
    )
    approved_m = client.post(
        f"/api/v1/merchants/{merchant_id}/verification/review",
        headers=admin_hdr,
        json={"decision": "approve", "notes": "Clean screening & KYB verified"},
    )
    assert approved_m.status_code == 200
    assert approved_m.json()["data"]["status"] == MerchantStatus.VERIFIED.value

    # 3. Customer wallet provisioning, funding, FX conversion quote, and multi-rail payments
    w_res = client.post(
        "/api/v1/wallets",
        headers=cust_hdr,
        json={"currency": Currency.USD.value, "wallet_type": "customer"},
    )
    assert w_res.status_code == 201
    wallet_id = w_res.json()["data"]["id"]
    assert (
        client.post(
            f"/api/v1/wallets/{wallet_id}/credit",
            headers=cust_hdr,
            json={"amount": "1200.00", "description": "ACH simulated wallet funding"},
        ).status_code
        == 200
    )

    fx_res = client.post(
        "/api/v1/payments/fx-quote",
        headers=cust_hdr,
        json={"amount": "250.00", "source_currency": "USD", "target_currency": "EUR"},
    )
    assert fx_res.status_code == 200

    # Payment A: Wallet rail auto-captured ($400.00)
    p_wallet = client.post(
        "/api/v1/payments",
        headers={**cust_hdr, "Idempotency-Key": "e2e-wallet-pay-01"},
        json={
            "merchant_id": merchant_id,
            "amount": "400.00",
            "currency": "USD",
            "payment_method": PaymentMethod.WALLET.value,
            "wallet_id": wallet_id,
            "description": "Annual Enterprise Tier",
        },
    )
    assert p_wallet.status_code == 201
    pay_wallet_data = p_wallet.json()["data"]

    # Payment B: Simulated Card delayed auth -> capture ($250.00)
    p_card = client.post(
        "/api/v1/payments",
        headers={**cust_hdr, "Idempotency-Key": "e2e-card-pay-02"},
        json={
            "merchant_id": merchant_id,
            "amount": "250.00",
            "currency": "USD",
            "payment_method": PaymentMethod.SIMULATED_CARD.value,
            "auto_capture": False,
            "description": "Add-on seats",
        },
    )
    assert p_card.status_code == 201
    pay_card_id = p_card.json()["data"]["id"]
    cap_card = client.post(
        f"/api/v1/payments/{pay_card_id}/capture",
        headers=merch_hdr,
        json={"amount": "250.00"},
    )
    assert cap_card.status_code == 200

    # 4. Dispute opened & won + partial refund ($50.00 on card payment)
    dsp = client.post(
        "/api/v1/disputes",
        headers=risk_hdr,
        json={
            "payment_reference": pay_wallet_data["payment_reference"],
            "disputed_amount": "400.00",
            "reason_code": "not_as_described",
        },
    )
    assert dsp.status_code == 201
    dsp_ref = dsp.json()["data"]["dispute_reference"]
    assert (
        client.post(
            f"/api/v1/disputes/{dsp_ref}/evidence",
            headers=merch_hdr,
            json={"evidence_type": "invoice", "summary": "Signed MSA and SLA delivery logs."},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/disputes/{dsp_ref}/resolve",
            headers=risk_hdr,
            json={"outcome": "won", "notes": "Merchant telemetry proves active provisioning."},
        ).status_code
        == 200
    )

    ref_res = client.post(
        "/api/v1/refunds",
        headers=merch_hdr,
        json={
            "payment_id": pay_card_id,
            "amount": "50.00",
            "reason": "Prorated seat downgrade credit",
        },
    )
    assert ref_res.status_code == 201

    # 5. Treasury Liquidity Forecast -> Settlement schedule -> fail -> retry -> SETTLED
    liq_before = client.get("/api/v1/settlements/liquidity-forecast", headers=fin_hdr)
    assert liq_before.status_code == 200

    stl = client.post(
        "/api/v1/settlements/schedule",
        headers=fin_hdr,
        json={"merchant_id": merchant_id, "currency": "USD"},
    )
    assert stl.status_code == 201
    stl_id = stl.json()["data"]["id"]
    assert Decimal(stl.json()["data"]["gross_amount"]) == Decimal("650.0000")
    assert Decimal(stl.json()["data"]["refund_deductions"]) == Decimal("50.0000")

    assert (
        client.post(
            f"/api/v1/settlements/{stl_id}/execute",
            headers=fin_hdr,
            json={"simulate_outcome": "fail", "failure_reason": "Transient rail outage"},
        ).json()["data"]["status"]
        == SettlementStatus.FAILED.value
    )
    retry_res = client.post(f"/api/v1/settlements/{stl_id}/retry", headers=fin_hdr)
    assert retry_res.status_code == 200
    assert retry_res.json()["data"]["status"] == SettlementStatus.SETTLED.value

    # 6. Auto-simulated clean Reconciliation
    now = datetime.now(UTC)
    recon = client.post(
        "/api/v1/reconciliation/run",
        headers=fin_hdr,
        json={
            "period_start": (now - timedelta(hours=1)).isoformat(),
            "period_end": (now + timedelta(hours=1)).isoformat(),
            "auto_simulate_gateway": True,
        },
    )
    assert recon.status_code == 201
    assert recon.json()["data"]["status"] == ReconciliationStatus.MATCHED.value

    # 7. Dashboards, GAAP Balance Sheet, Invariants, Executive PDF, Audit Chain, & Diagnostics
    assert client.get("/api/v1/dashboards/admin", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/dashboards/merchant", headers=merch_hdr).status_code == 200
    assert client.get("/api/v1/dashboards/customer", headers=cust_hdr).status_code == 200

    bs = client.get("/api/v1/ledger/statements/balance-sheet", headers=fin_hdr).json()["data"]
    assert bs["is_balanced"] is True

    inv = client.get("/api/v1/ledger/statements/verify-invariants", headers=fin_hdr).json()["data"]
    assert inv["all_passed"] is True
    assert inv["violations"] == []

    pdf_res = client.get("/api/v1/reports/summary/export?format=pdf", headers=admin_hdr)
    assert pdf_res.status_code == 200
    assert pdf_res.content.startswith(b"%PDF-1.")

    chain = client.get("/api/v1/audit/verify-chain", headers=admin_hdr).json()["data"]
    assert chain["is_valid"] is True

    diag = client.get("/api/v1/ops/diagnostics", headers=admin_hdr).json()["data"]
    assert diag["overall_healthy"] is True


def test_developer_api_client_rotation_webhooks_and_programmatic_access(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify full API client issuance, rotation, webhook HMAC signing, and revocation."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "e2e_dev@example.com",
            "username": "e2e_dev",
            "password": "DevPass!2026",
            "full_name": "E2E Developer",
            "account_type": "merchant",
        },
    )
    assert reg.status_code == 201
    hdr = {"Authorization": f"Bearer {reg.json()['data']['access_token']}"}

    created = client.post(
        "/api/v1/api-clients",
        headers=hdr,
        json={
            "client_name": "E2E Integration App",
            "scopes": ["payments:read", "reports:read"],
            "rate_limit_per_minute": 300,
        },
    )
    assert created.status_code == 201
    client_id = created.json()["data"]["id"]
    key_v1 = created.json()["data"]["raw_api_key"]

    assert (
        client.get("/api/v1/ops/programmatic/ping", headers={"X-API-Key": key_v1}).status_code
        == 200
    )

    # Rotate key -> key_v1 invalidated immediately, key_v2 succeeds
    rotated = client.post(f"/api/v1/api-clients/{client_id}/rotate", headers=hdr)
    assert rotated.status_code == 200
    key_v2 = rotated.json()["data"]["raw_api_key"]
    assert key_v2 != key_v1

    assert (
        client.get("/api/v1/ops/programmatic/ping", headers={"X-API-Key": key_v1}).status_code
        == 401
    )
    assert (
        client.get("/api/v1/ops/programmatic/ping", headers={"X-API-Key": key_v2}).status_code
        == 200
    )

    # Generate webhook signature via REST endpoint and verify cryptographically
    wh_secret = "whsec_e2e_verification_key_01"
    signed_res = client.post(
        "/api/v1/ops/webhooks/test-sign",
        headers=hdr,
        json={
            "secret": wh_secret,
            "event_type": "settlement.settled",
            "payload": {"merchant_code": "mrc_e2e", "net_payout": "600.00"},
        },
    )
    assert signed_res.status_code == 200
    signed_data = signed_res.json()["data"]
    assert WebhookPayloadSigner.verify_signature(
        secret=wh_secret,
        payload_json=signed_data["payload_json"],
        signature_header=signed_data["signature_header"],
    )

    # Revoke key -> key_v2 stops working
    revoked = client.delete(f"/api/v1/api-clients/{client_id}", headers=hdr)
    assert revoked.status_code == 200
    assert (
        client.get("/api/v1/ops/programmatic/ping", headers={"X-API-Key": key_v2}).status_code
        == 401
    )
