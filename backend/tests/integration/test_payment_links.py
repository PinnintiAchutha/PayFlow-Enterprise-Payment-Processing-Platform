"""Unit and REST integration tests for Hosted Payment Links & QR Checkout flows."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.v1.payment_links import reset_payment_links_for_tests
from app.core.config import Settings
from app.core.constants import Currency, UserRole
from app.core.exceptions import ConflictError, LimitExceededError, ValidationError
from app.core.seeder import EnterpriseSeeder
from app.merchants.service import MerchantService
from app.payments.payment_links import PaymentLinkManager, PaymentLinkStatus
from app.schemas.auth import RegisterRequest
from app.schemas.users_merchants import (
    MerchantRegisterRequest,
    MerchantVerificationDecisionRequest,
    MerchantVerificationSubmitRequest,
)
from app.services.auth_service import AuthService


def test_payment_links_unit_expiry_redemption_caps_and_tip_validation() -> None:
    """Verify hosted link QR generation, single/multi redemption exhaustion, tips, & expiry."""
    mgr = PaymentLinkManager()
    t0 = datetime(2026, 10, 10, 10, 0, tzinfo=UTC)

    link = mgr.create_link(
        merchant_id="mrc_1",
        created_by_user_id="usr_1",
        title="Annual Pro License",
        amount=Decimal("100.00"),
        currency=Currency.USD,
        allow_custom_tip=True,
        max_redemptions=2,
        ttl_hours=24,
        now=t0,
    )
    assert link.status == PaymentLinkStatus.ACTIVE
    assert "payflow://pay?" in link.qr_payload_uri
    assert link.checkout_url.endswith(link.link_reference)

    # Tip exceeding base amount rejected
    with pytest.raises(LimitExceededError):
        mgr.redeem_link(link.link_reference, tip_amount=Decimal("150.00"), now=t0)

    r1 = mgr.redeem_link(link.link_reference, tip_amount=Decimal("15.00"), now=t0)
    assert r1.total_charged == Decimal("115.00")
    assert r1.remaining_redemptions == 1

    r2 = mgr.redeem_link(link.link_reference, now=t0 + timedelta(hours=1))
    assert r2.remaining_redemptions == 0
    assert mgr.get_link(link.link_reference).status == PaymentLinkStatus.COMPLETED

    # Third redemption rejected once COMPLETED
    with pytest.raises(ConflictError, match="exhausted"):
        mgr.redeem_link(link.link_reference, now=t0 + timedelta(hours=2))

    # Expiry guard
    exp_link = mgr.create_link(
        merchant_id="mrc_1",
        created_by_user_id="usr_1",
        title="Flash Promo",
        amount=Decimal("25.00"),
        ttl_hours=1,
        now=t0,
    )
    with pytest.raises(ConflictError, match="expired"):
        mgr.redeem_link(exp_link.link_reference, now=t0 + timedelta(hours=2))

    no_tip = mgr.create_link(
        merchant_id="mrc_1",
        created_by_user_id="usr_1",
        title="Fixed Fee",
        amount=Decimal("50.00"),
        allow_custom_tip=False,
        now=t0,
    )
    with pytest.raises(ValidationError, match="custom tips"):
        mgr.redeem_link(no_tip.link_reference, tip_amount=Decimal("5.00"), now=t0)


def test_payment_links_rest_api_workflow_and_tenant_ownership(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Exercise HTTP payment link creation, redemption, cross-merchant guard & deactivation."""
    reset_payment_links_for_tests()
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    admin, admin_tok = auth.register_user(
        RegisterRequest(
            email="pl_admin@example.com",
            username="pl_admin",
            password="AdminPass!2026",
            full_name="PL Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    m1, m1_tok = auth.register_user(
        RegisterRequest(
            email="pl_m1@example.com",
            username="pl_m1",
            password="MerchPass!2026",
            full_name="PL Merchant 1",
        )
    )
    auth.assign_role(target_user_id=m1.id, role_name=UserRole.MERCHANT, actor_id=admin.id)

    m2, m2_tok = auth.register_user(
        RegisterRequest(
            email="pl_m2@example.com",
            username="pl_m2",
            password="MerchPass!2026",
            full_name="PL Merchant 2",
        )
    )
    auth.assign_role(target_user_id=m2.id, role_name=UserRole.MERCHANT, actor_id=admin.id)

    _, cust_tok = auth.register_user(
        RegisterRequest(
            email="pl_cust@example.com",
            username="pl_cust",
            password="CustPass!2026",
            full_name="PL Buyer",
        )
    )

    m_svc = MerchantService(db_session)
    merch1 = m_svc.register_merchant(
        m1.id,
        MerchantRegisterRequest(
            business_name="LinkShop One",
            legal_name="LinkShop One LLC",
            registration_number="REG-PL-100",
            business_category="retail",
            support_email="support@linkshop.example.com",
            country_code="US",
            settlement_currency=Currency.USD,
        ),
    )
    m_svc.submit_for_verification(
        merch1.id,
        MerchantVerificationSubmitRequest(notes="KYB ok"),
        actor_id=m1.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    m_svc.review_verification(
        merch1.id,
        MerchantVerificationDecisionRequest(decision="approve", notes="OK"),
        reviewer_id=admin.id,
    )

    m1_hdr = {"Authorization": f"Bearer {m1_tok.access_token}"}
    m2_hdr = {"Authorization": f"Bearer {m2_tok.access_token}"}
    cust_hdr = {"Authorization": f"Bearer {cust_tok.access_token}"}

    # Merchant 2 blocked from creating a link under Merchant 1's business
    assert (
        client.post(
            "/api/v1/payment-links",
            headers=m2_hdr,
            json={"merchant_id": merch1.id, "title": "Spoofed Link", "amount": "20.00"},
        ).status_code
        == 403
    )

    created = client.post(
        "/api/v1/payment-links",
        headers=m1_hdr,
        json={
            "merchant_id": merch1.id,
            "title": "Workshop Seat Ticket",
            "amount": "150.00",
            "currency": "USD",
            "allow_custom_tip": True,
            "max_redemptions": 3,
        },
    )
    assert created.status_code == 201
    link_ref = created.json()["data"]["link_reference"]

    # Customer redeems link with $10.00 tip -> total_charged = $160.00
    redeemed = client.post(
        f"/api/v1/payment-links/{link_ref}/redeem",
        headers=cust_hdr,
        json={"tip_amount": "10.00"},
    )
    assert redeemed.status_code == 200
    assert Decimal(redeemed.json()["data"]["total_charged"]) == Decimal("160.00")
    assert redeemed.json()["data"]["remaining_redemptions"] == 2

    # Merchant 2 cannot deactivate Merchant 1's link
    assert (
        client.post(
            f"/api/v1/payment-links/{link_ref}/deactivate",
            headers=m2_hdr,
        ).status_code
        == 403
    )

    deact = client.post(f"/api/v1/payment-links/{link_ref}/deactivate", headers=m1_hdr)
    assert deact.status_code == 200
    assert deact.json()["data"]["status"] == PaymentLinkStatus.DEACTIVATED.value

    # Redeeming deactivated link rejected -> 409
    assert (
        client.post(
            f"/api/v1/payment-links/{link_ref}/redeem",
            headers=cust_hdr,
            json={"tip_amount": "0.00"},
        ).status_code
        == 409
    )
