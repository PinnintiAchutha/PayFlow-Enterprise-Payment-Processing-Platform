"""Unit tests for DashboardService across Admin, Merchant, and Customer views."""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import (
    MerchantStatus,
    PaymentStatus,
    RefundStatus,
    SettlementStatus,
    TransactionStatus,
    TransactionType,
)
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.finance_compliance import Settlement
from app.models.payments_wallets import Payment, Refund, Transaction, Wallet
from app.models.users_merchants import Merchant
from app.security.passwords import hash_password
from app.services.dashboard_service import DashboardService


def test_dashboard_service_admin_merchant_and_customer_aggregations(db_session: Session) -> None:
    suffix = generate_reference("db")
    admin = User(
        email=f"db_admin_{suffix}@example.com",
        username=f"db_admin_{suffix}",
        password_hash=hash_password("DashPass!2026"),
        full_name="Dash Admin",
        is_active=True,
        is_verified=True,
    )
    merch_owner = User(
        email=f"db_merch_{suffix}@example.com",
        username=f"db_merch_{suffix}",
        password_hash=hash_password("DashPass!2026"),
        full_name="Dash Merchant",
        is_active=True,
        is_verified=True,
    )
    cust = User(
        email=f"db_cust_{suffix}@example.com",
        username=f"db_cust_{suffix}",
        password_hash=hash_password("DashPass!2026"),
        full_name="Dash Customer",
        is_active=True,
        is_verified=True,
    )
    db_session.add_all([admin, merch_owner, cust])
    db_session.flush()

    merchant = Merchant(
        owner_user_id=merch_owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Dashboard Store",
        legal_name="Dashboard Store LLC",
        registration_number=f"REG-{suffix}",
        business_category="retail",
        support_email="dash@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.flush()

    wallet = Wallet(
        wallet_reference=generate_reference("wal"),
        owner_user_id=cust.id,
        currency="USD",
        available_balance=Decimal("420.50"),
    )
    payment = Payment(
        payment_reference=generate_reference("pay"),
        merchant_id=merchant.id,
        customer_user_id=cust.id,
        amount=Decimal("200.00"),
        fee_amount=Decimal("5.30"),
        net_amount=Decimal("194.70"),
        captured_amount=Decimal("200.00"),
        currency="USD",
        status=PaymentStatus.CAPTURED.value,
    )
    db_session.add_all([wallet, payment])
    db_session.flush()

    refund = Refund(
        refund_reference=generate_reference("ref"),
        payment_id=payment.id,
        merchant_id=merchant.id,
        requested_by=merch_owner.id,
        amount=Decimal("25.00"),
        currency="USD",
        status=RefundStatus.COMPLETED.value,
        reason="Dash refund test",
    )
    tx_unsettled = Transaction(
        transaction_reference=generate_reference("txn"),
        payment_id=payment.id,
        merchant_id=merchant.id,
        customer_user_id=cust.id,
        transaction_type=TransactionType.PAYMENT.value,
        status=TransactionStatus.COMPLETED.value,
        amount=Decimal("200.00"),
        fee_amount=Decimal("5.30"),
        net_amount=Decimal("194.70"),
        currency="USD",
        settled=False,
    )
    stl = Settlement(
        settlement_reference=generate_reference("stl"),
        merchant_id=merchant.id,
        currency="USD",
        gross_amount=Decimal("100.00"),
        fee_amount=Decimal("2.80"),
        refund_deductions=Decimal("0.00"),
        net_payout_amount=Decimal("97.20"),
        status=SettlementStatus.SETTLED.value,
        scheduled_for=payment.created_at,
        settled_at=payment.created_at,
    )
    db_session.add_all([refund, tx_unsettled, stl])
    db_session.flush()

    svc = DashboardService(db_session)

    admin_dash = svc.get_admin_dashboard(viewer_user_id=admin.id)
    assert admin_dash.total_users == 3
    assert admin_dash.verified_merchants == 1
    assert admin_dash.gross_payment_volume == Decimal("200.00")
    assert admin_dash.simulated_platform_revenue == Decimal("5.30")
    assert admin_dash.refund_volume == Decimal("25.00")
    assert admin_dash.settled_payout_volume == Decimal("97.20")

    merch_dash = svc.get_merchant_dashboard(owner_user_id=merch_owner.id)
    assert merch_dash.merchant is not None
    assert merch_dash.gross_sales_volume == Decimal("200.00")
    assert merch_dash.unsettled_net_amount == Decimal("194.70")
    assert merch_dash.settled_payout_volume == Decimal("97.20")

    cust_dash = svc.get_customer_dashboard(customer_user_id=cust.id)
    assert cust_dash.total_spent_amount == Decimal("200.00")
    assert cust_dash.total_refunded_amount == Decimal("25.00")
    assert cust_dash.total_wallet_available_balance == Decimal("420.50")
    assert len(cust_dash.wallets) == 1
