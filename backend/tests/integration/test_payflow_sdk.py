"""Integration tests exercising PayFlowClient SDK end-to-end against live FastAPI routes."""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import SettlementStatus, UserRole
from app.schemas.auth import RegisterRequest
from app.sdk.client import PayFlowClient
from app.sdk.exceptions import PayFlowSDKAuthError
from app.services.auth_service import AuthService


def test_payflow_sdk_end_to_end_merchant_payment_refund_settlement_and_pdf(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Typed PayFlowClient drives the complete enterprise financial workflow cleanly."""
    auth = AuthService(db_session, settings=test_settings)
    admin, admin_tokens = auth.register_user(
        RegisterRequest(
            email="sdk_admin@example.com",
            username="sdk_admin",
            password="AdminPass!2026",
            full_name="SDK Admin",
        )
    )
    auth.assign_role(
        target_user_id=admin.id,
        role_name=UserRole.SUPER_ADMIN,
        actor_id=admin.id,
    )

    admin_sdk = PayFlowClient(access_token=admin_tokens.access_token, http_client=client)
    merch_sdk = PayFlowClient(http_client=client)
    cust_sdk = PayFlowClient(http_client=client)

    merch_sdk.register(
        email="sdk_merch@example.com",
        username="sdk_merch",
        password="MerchantPass!2026",
        full_name="SDK Merchant",
        account_type="merchant",
    )
    cust_sdk.register(
        email="sdk_cust@example.com",
        username="sdk_cust",
        password="CustomerPass!2026",
        full_name="SDK Customer",
        account_type="customer",
    )

    # Customer cannot create a merchant profile
    with pytest.raises(PayFlowSDKAuthError):
        cust_sdk.register_merchant(
            business_name="Denied",
            legal_name="Denied LLC",
            registration_number="REG-DENIED",
            business_category="retail",
            support_email="d@example.com",
        )

    merchant = merch_sdk.register_merchant(
        business_name="SDK Demo Store",
        legal_name="SDK Demo Store LLC",
        registration_number="REG-SDK-001",
        business_category="retail",
        support_email="sdkstore@example.com",
    )
    merch_sdk.submit_merchant_verification(merchant["id"], notes="Ready for KYC")
    verified = admin_sdk.review_merchant_verification(
        merchant["id"], decision="approve", notes="Approved by SDK Admin"
    )
    assert verified["status"] == "verified"

    wallet = cust_sdk.create_wallet(currency="USD")
    credited = cust_sdk.credit_wallet(wallet["id"], amount="500.00", description="SDK deposit")
    assert Decimal(credited["balance_after"]) == Decimal("500.00")

    pay = cust_sdk.initiate_payment(
        merchant_id=merchant["id"],
        amount="200.00",
        idempotency_key="sdk-idem-001",
    )
    assert pay["status"] == "captured"

    refund = merch_sdk.create_refund(payment_id=pay["id"], amount="40.00", reason="SDK refund")
    assert refund["status"] == "completed"

    stl = admin_sdk.schedule_settlement(merchant_id=merchant["id"], currency="USD")
    settled = admin_sdk.execute_settlement(stl["id"])
    assert settled["status"] == SettlementStatus.SETTLED.value

    pdf_bytes = admin_sdk.export_executive_pdf()
    assert pdf_bytes.startswith(b"%PDF-")
