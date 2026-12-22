"""Unit and integration tests for Marketplace Multi-Party Splits & Escrow Lifecycle."""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.v1.escrow import reset_escrow_for_tests
from app.core.config import Settings
from app.core.constants import Currency, MerchantStatus, UserRole
from app.core.exceptions import ConflictError, LimitExceededError, ValidationError
from app.core.seeder import EnterpriseSeeder
from app.models.users_merchants import Merchant
from app.payments.escrow import EscrowStatus, MarketplaceEscrowEngine, SplitRuleInput
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_escrow_unit_penny_exact_split_jpy_and_milestone_clawback() -> None:
    """Verify multi-way Decimal splits sum strictly without rounding loss in USD and JPY."""
    engine = MarketplaceEscrowEngine()

    # Invalid bps sum != 10000 rejected
    with pytest.raises(ValidationError, match="10000 bps"):
        engine.create_split_escrow(
            payment_reference="pay_bad_bps",
            gross_amount=Decimal("100.00"),
            currency=Currency.USD,
            splits=[
                SplitRuleInput("mrc_seller", "seller", 8000),
                SplitRuleInput("mrc_plat", "platform_fee", 1000),
            ],
        )

    # Odd penny amount ($100.01) across 3 equal-ish splits preserves exact sum
    usd_order = engine.create_split_escrow(
        payment_reference="pay_odd_usd",
        gross_amount=Decimal("100.01"),
        currency=Currency.USD,
        splits=[
            SplitRuleInput("mrc_seller", "seller", 8500),
            SplitRuleInput("mrc_referrer", "referrer", 500),
            SplitRuleInput("mrc_platform", "platform_fee", 1000),
        ],
    )
    assert usd_order.status == EscrowStatus.HELD
    assert (
        sum((a.initial_amount for a in usd_order.allocations), start=Decimal("0"))
        == Decimal("100.01")
    )

    # JPY 0-decimal rounding parity across 3 participants
    jpy_order = engine.create_split_escrow(
        payment_reference="pay_odd_jpy",
        gross_amount=Decimal("999"),
        currency=Currency.JPY,
        splits=[
            SplitRuleInput("mrc_seller", "seller", 3333),
            SplitRuleInput("mrc_referrer", "referrer", 3333),
            SplitRuleInput("mrc_platform", "platform_fee", 3334),
        ],
    )
    assert (
        sum((a.initial_amount for a in jpy_order.allocations), start=Decimal("0"))
        == Decimal("999")
    )

    # Duplicate payment reference rejected
    with pytest.raises(ConflictError):
        engine.create_split_escrow(
            payment_reference="pay_odd_usd",
            gross_amount=Decimal("100.01"),
            currency=Currency.USD,
            splits=[SplitRuleInput("mrc_seller", "seller", 10000)],
        )

    # Partial release ($40.00), freeze blocks release, unfreeze restores, clawback remainder
    partial = engine.release_funds(usd_order.escrow_reference, amount=Decimal("40.00"))
    assert partial.status == EscrowStatus.PARTIALLY_RELEASED
    assert partial.total_released == Decimal("40.00")
    assert partial.total_held == Decimal("60.01")

    engine.freeze_for_dispute(usd_order.escrow_reference, reason="Chargeback filed")
    with pytest.raises(ConflictError, match="frozen"):
        engine.release_funds(usd_order.escrow_reference, amount=Decimal("10.00"))

    resumed = engine.unfreeze_escrow(usd_order.escrow_reference)
    assert resumed.status == EscrowStatus.PARTIALLY_RELEASED

    # Over-clawback > $60.01 rejected
    with pytest.raises(LimitExceededError):
        engine.clawback_for_refund(usd_order.escrow_reference, refund_amount=Decimal("70.00"))

    # Exact clawback of remaining $60.01 clears held balance cleanly
    clawed = engine.clawback_for_refund(usd_order.escrow_reference, refund_amount=Decimal("60.01"))
    assert clawed.total_held == Decimal("0.00")
    assert clawed.total_clawed_back == Decimal("60.01")


def test_escrow_rest_endpoints_workflow_and_tenant_isolation(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Exercise split escrow API creation, freeze/unfreeze, milestone release & RBAC."""
    reset_escrow_for_tests()
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    admin, admin_tok = auth.register_user(
        RegisterRequest(
            email="esc_admin@example.com",
            username="esc_admin",
            password="AdminPass!2026",
            full_name="Escrow Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    fin, fin_tok = auth.register_user(
        RegisterRequest(
            email="esc_fin@example.com",
            username="esc_fin",
            password="FinPass!2026",
            full_name="Escrow Finance",
        )
    )
    auth.assign_role(target_user_id=fin.id, role_name=UserRole.FINANCE_OPERATOR, actor_id=admin.id)

    risk, risk_tok = auth.register_user(
        RegisterRequest(
            email="esc_risk@example.com",
            username="esc_risk",
            password="RiskPass!2026",
            full_name="Escrow Risk",
        )
    )
    auth.assign_role(target_user_id=risk.id, role_name=UserRole.RISK_ANALYST, actor_id=admin.id)

    m_unrelated, m_unrel_tok = auth.register_user(
        RegisterRequest(
            email="esc_other_m@example.com",
            username="esc_other_m",
            password="MerchPass!2026",
            full_name="Unrelated Merchant",
        )
    )
    auth.assign_role(
        target_user_id=m_unrelated.id, role_name=UserRole.MERCHANT, actor_id=admin.id
    )

    _, cust_tok = auth.register_user(
        RegisterRequest(
            email="esc_cust@example.com",
            username="esc_cust",
            password="CustPass!2026",
            full_name="Escrow Buyer",
        )
    )

    merch = db_session.query(Merchant).filter(
        Merchant.status == MerchantStatus.VERIFIED.value
    ).first()
    assert merch is not None

    fin_hdr = {"Authorization": f"Bearer {fin_tok.access_token}"}
    risk_hdr = {"Authorization": f"Bearer {risk_tok.access_token}"}
    cust_hdr = {"Authorization": f"Bearer {cust_tok.access_token}"}
    unrel_hdr = {"Authorization": f"Bearer {m_unrel_tok.access_token}"}

    # Reject float amount
    assert (
        client.post(
            "/api/v1/escrow/split-orders",
            headers=cust_hdr,
            json={
                "payment_reference": "pay_esc_float",
                "gross_amount": 100.5,
                "currency": "USD",
                "splits": [
                    {
                        "recipient_merchant_id": merch.id,
                        "role": "seller",
                        "weight_bps": 10000,
                    }
                ],
            },
        ).status_code
        == 422
    )

    create_res = client.post(
        "/api/v1/escrow/split-orders",
        headers=cust_hdr,
        json={
            "payment_reference": "pay_esc_api_01",
            "gross_amount": "500.00",
            "currency": "USD",
            "splits": [
                {"recipient_merchant_id": merch.id, "role": "seller", "weight_bps": 8500},
                {
                    "recipient_merchant_id": "mrc_platform_hq",
                    "role": "platform_fee",
                    "weight_bps": 1500,
                },
            ],
        },
    )
    assert create_res.status_code == 201
    order = create_res.json()["data"]
    esc_ref = order["escrow_reference"]
    assert Decimal(order["total_held"]) == Decimal("500.00")

    # Unrelated merchant cannot inspect split escrow order or recipient balance
    assert (
        client.get(f"/api/v1/escrow/split-orders/{esc_ref}", headers=unrel_hdr).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/escrow/recipients/{merch.id}/balance", headers=unrel_hdr).status_code
        == 403
    )

    # Customer cannot release escrow
    assert (
        client.post(
            f"/api/v1/escrow/split-orders/{esc_ref}/release",
            headers=cust_hdr,
            json={"amount": "200.00"},
        ).status_code
        == 403
    )

    # Partial release -> risk freezes -> finance blocked -> unfreeze -> full release
    rel1 = client.post(
        f"/api/v1/escrow/split-orders/{esc_ref}/release",
        headers=fin_hdr,
        json={"amount": "200.00", "notes": "First milestone delivery confirmed"},
    )
    assert rel1.status_code == 200
    assert rel1.json()["data"]["status"] == EscrowStatus.PARTIALLY_RELEASED.value

    frz = client.post(
        f"/api/v1/escrow/split-orders/{esc_ref}/freeze",
        headers=risk_hdr,
        json={"reason": "Quality dispute check"},
    )
    assert frz.status_code == 200
    assert frz.json()["data"]["status"] == EscrowStatus.FROZEN_DISPUTE.value

    assert (
        client.post(
            f"/api/v1/escrow/split-orders/{esc_ref}/release",
            headers=fin_hdr,
            json={},
        ).status_code
        == 409
    )

    unfrz = client.post(f"/api/v1/escrow/split-orders/{esc_ref}/unfreeze", headers=risk_hdr)
    assert unfrz.status_code == 200

    rel2 = client.post(
        f"/api/v1/escrow/split-orders/{esc_ref}/release",
        headers=fin_hdr,
        json={"notes": "Final completion release"},
    )
    assert rel2.status_code == 200
    assert rel2.json()["data"]["status"] == EscrowStatus.RELEASED.value
    assert Decimal(rel2.json()["data"]["total_released"]) == Decimal("500.00")

    bal_res = client.get(
        f"/api/v1/escrow/recipients/{merch.id}/balance?currency=USD",
        headers=fin_hdr,
    )
    assert bal_res.status_code == 200
    bal = bal_res.json()["data"]
    assert Decimal(bal["total_released_amount"]) == Decimal("425.00")  # 85% of $500
    assert Decimal(bal["total_held_amount"]) == Decimal("0.00")
