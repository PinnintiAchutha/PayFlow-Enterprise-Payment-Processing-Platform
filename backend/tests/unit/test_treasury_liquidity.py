"""Unit tests for TreasuryLiquidityForecaster across multi-currency exposures."""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import (
    Currency,
    MerchantStatus,
    SettlementStatus,
    TransactionStatus,
    TransactionType,
    WalletStatus,
)
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.finance_compliance import Settlement
from app.models.payments_wallets import Transaction, Wallet
from app.models.users_merchants import Merchant
from app.security.passwords import hash_password
from app.settlements.liquidity import TreasuryLiquidityForecaster


def test_treasury_liquidity_forecaster_multi_currency_and_alerts(db_session: Session) -> None:
    suffix = generate_reference("lq")
    user = User(
        email=f"lq_{suffix}@example.com",
        username=f"lq_{suffix}",
        password_hash=hash_password("Treasury!2026", rounds=4),
        full_name="Treasury User",
        is_active=True,
        is_verified=True,
    )
    db_session.add(user)
    db_session.flush()

    merch = Merchant(
        owner_user_id=user.id,
        merchant_code=generate_reference("mrc"),
        business_name="Treasury Co",
        legal_name="Treasury Co LLC",
        registration_number=f"REG-{suffix}",
        business_category="retail",
        support_email="treasury@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merch)
    db_session.flush()

    db_session.add(
        Settlement(
            settlement_reference=generate_reference("stl"),
            merchant_id=merch.id,
            currency="USD",
            gross_amount=Decimal("600.00"),
            fee_amount=Decimal("15.00"),
            refund_deductions=Decimal("0.00"),
            net_payout_amount=Decimal("585.00"),
            status=SettlementStatus.SCHEDULED.value,
            scheduled_for=datetime.now(UTC),
        )
    )
    db_session.add(
        Transaction(
            transaction_reference=generate_reference("txn"),
            merchant_id=merch.id,
            customer_user_id=user.id,
            transaction_type=TransactionType.PAYMENT.value,
            status=TransactionStatus.COMPLETED.value,
            amount=Decimal("200.00"),
            fee_amount=Decimal("5.30"),
            net_amount=Decimal("194.70"),
            currency="EUR",
            settled=False,
        )
    )
    db_session.add(
        Wallet(
            wallet_reference=generate_reference("wal"),
            owner_user_id=user.id,
            currency="USD",
            status=WalletStatus.ACTIVE.value,
            available_balance=Decimal("1000.00"),
        )
    )
    db_session.flush()

    forecaster = TreasuryLiquidityForecaster(db_session)
    report = forecaster.build_forecast(
        reporting_currency=Currency.USD,
        warning_obligation_threshold=Decimal("500.00"),
    )
    assert report.currencies_with_exposure == 2
    assert report.total_wallet_float_reporting == Decimal("1000.00")
    assert report.total_obligations_reporting > Decimal("585.00")
    assert len(report.alerts) == 1
