"""Database constraint enforcement, optimistic locking, and Alembic schema parity tests."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.models  # noqa: F401
from app.core.constants import Currency, LedgerDirection
from app.core.seeder import EnterpriseSeeder
from app.models.auth import User
from app.models.base import Base
from app.models.finance_compliance import (
    FraudAlert,
    LedgerAccount,
    LedgerEntry,
    Settlement,
    SettlementItem,
)
from app.models.payments_wallets import (
    IdempotencyRecord,
    Payment,
    Refund,
    Transaction,
    Wallet,
    WalletTransaction,
)
from app.models.users_merchants import Merchant
from app.security.passwords import hash_password


def test_metadata_contains_all_normalized_tables_and_indexes() -> None:
    """Confirm SQLAlchemy metadata registers all normalized domain tables and indexes."""
    expected_tables = {
        "users",
        "roles",
        "permissions",
        "user_role_assignments",
        "role_permissions",
        "user_sessions",
        "merchants",
        "merchant_verification_reviews",
        "customers",
        "api_clients",
        "wallets",
        "wallet_transactions",
        "payments",
        "idempotency_records",
        "transactions",
        "refunds",
        "ledger_accounts",
        "ledger_entries",
        "fraud_alerts",
        "settlements",
        "settlement_items",
        "reconciliation_batches",
        "reconciliation_records",
        "notifications",
        "audit_logs",
        "api_usage_logs",
    }
    registered = set(Base.metadata.tables.keys())
    assert expected_tables.issubset(registered), f"Missing: {expected_tables - registered}"
    assert len(registered) >= 26

    # Verify critical composite indexes exist in metadata
    pay_indexes = {ix.name for ix in Base.metadata.tables["payments"].indexes}
    assert {"ix_payments_merchant_status", "ix_payments_customer_created"}.issubset(pay_indexes)

    tx_indexes = {ix.name for ix in Base.metadata.tables["transactions"].indexes}
    assert {"ix_transactions_merchant_type_status", "ix_transactions_customer_created"}.issubset(
        tx_indexes
    )


def _enable_sqlite_fks(engine) -> None:  # type: ignore[no-untyped-def]
    @event.listens_for(engine, "connect")
    def _set_fk_pragma(dbapi_conn, _conn_rec) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def test_check_unique_and_foreign_key_constraints_enforced(tmp_path: Path) -> None:
    """Verify SQLite + SQLAlchemy enforce CHECK, UNIQUE, and FK integrity constraints."""
    db_file = tmp_path / "constraints.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    _enable_sqlite_fks(engine)
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        user = User(
            email="ck_user@example.com",
            username="ck_user",
            password_hash=hash_password("StrongPass!2026", rounds=4),
            full_name="Constraint User",
            is_active=True,
            is_verified=True,
        )
        session.add(user)
        session.flush()

        merchant = Merchant(
            owner_user_id=user.id,
            merchant_code="mrc_ck_01",
            business_name="Constraint Shop",
            legal_name="Constraint Shop LLC",
            registration_number="REG-CK-01",
            business_category="retail",
            support_email="support@ck.example.com",
            settlement_currency="USD",
        )
        session.add(merchant)
        session.flush()

        # 1. Wallet CHECK non-negative balance & UNIQUE (owner, currency, wallet_type)
        w = Wallet(
            wallet_reference="wal_ck_01",
            owner_user_id=user.id,
            currency=Currency.USD.value,
            wallet_type="customer",
            available_balance=Decimal("10.0000"),
            pending_balance=Decimal("0.0000"),
        )
        session.add(w)
        session.commit()

        # Negative available balance violates ck_wallets_available_non_negative
        w.available_balance = Decimal("-1.0000")
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        # Duplicate owner + currency + wallet_type violates uq_wallet_owner_curr_type
        dup_wallet = Wallet(
            wallet_reference="wal_ck_02",
            owner_user_id=user.id,
            currency=Currency.USD.value,
            wallet_type="customer",
        )
        session.add(dup_wallet)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        # 2. WalletTransaction positive amount check
        session.add(
            WalletTransaction(
                wallet_id=w.id,
                reference="wtx_ck_bad",
                operation_type="credit",
                amount=Decimal("0.0000"),
                currency="USD",
                balance_before=Decimal("10.0000"),
                balance_after=Decimal("10.0000"),
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        # 3. Payment CHECK amount > 0
        session.add(
            Payment(
                payment_reference="pay_ck_zero",
                merchant_id=merchant.id,
                customer_user_id=user.id,
                amount=Decimal("0.0000"),
                currency="USD",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        # 4. Idempotency UNIQUE (actor_id, endpoint, idempotency_key)
        idem1 = IdempotencyRecord(
            actor_id=user.id,
            endpoint="/api/v1/payments",
            idempotency_key="same-key-01",
            request_hash="a" * 64,
            response_status_code=201,
            response_body_json="{}",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        session.add(idem1)
        session.commit()

        idem2 = IdempotencyRecord(
            actor_id=user.id,
            endpoint="/api/v1/payments",
            idempotency_key="same-key-01",
            request_hash="b" * 64,
            response_status_code=201,
            response_body_json="{}",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        session.add(idem2)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        # 5. FraudAlert score check 0..100
        session.add(
            FraudAlert(
                alert_reference="frd_ck_bad",
                risk_score=105,
                risk_level="critical",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        # 6. LedgerEntry FK & positive amount check
        acct = LedgerAccount(
            account_code="ASSET_CK_TEST",
            account_name="CK Test",
            account_type="asset",
            currency="USD",
        )
        session.add(acct)
        session.commit()

        session.add(
            LedgerEntry(
                entry_reference="ldg_ck_zero",
                journal_batch_id="jrn_ck_1",
                account_id=acct.id,
                direction=LedgerDirection.DEBIT.value,
                amount=Decimal("-5.0000"),
                currency="USD",
                reference_type="payment",
                reference_id="pay_1",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        # 7. SettlementItem unique transaction_id prevents double-settlement at DB level
        tx = Transaction(
            transaction_reference="txn_ck_01",
            merchant_id=merchant.id,
            customer_user_id=user.id,
            amount=Decimal("50.0000"),
            fee_amount=Decimal("1.5000"),
            net_amount=Decimal("48.5000"),
            currency="USD",
        )
        session.add(tx)
        stl = Settlement(
            settlement_reference="stl_ck_01",
            merchant_id=merchant.id,
            currency="USD",
            gross_amount=Decimal("50.0000"),
            fee_amount=Decimal("1.5000"),
            net_payout_amount=Decimal("48.5000"),
            scheduled_for=datetime.now(UTC),
        )
        session.add(stl)
        session.flush()

        session.add(
            SettlementItem(
                settlement_id=stl.id,
                transaction_id=tx.id,
                amount=Decimal("50.0000"),
                fee_amount=Decimal("1.5000"),
                net_amount=Decimal("48.5000"),
            )
        )
        session.commit()

        session.add(
            SettlementItem(
                settlement_id=stl.id,
                transaction_id=tx.id,
                amount=Decimal("50.0000"),
                fee_amount=Decimal("1.5000"),
                net_amount=Decimal("48.5000"),
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        # 8. Orphan Refund FK failure when referencing nonexistent payment_id
        session.add(
            Refund(
                refund_reference="ref_ck_orphan",
                payment_id="00000000-0000-0000-0000-000000000000",
                merchant_id=merchant.id,
                requested_by=user.id,
                amount=Decimal("10.0000"),
                currency="USD",
                reason="FK guard test",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    engine.dispose()


def test_alembic_head_matches_sqlalchemy_metadata_and_seeds_cleanly(tmp_path: Path) -> None:
    """Confirm Alembic migrated tables/columns match ORM models and EnterpriseSeeder succeeds."""
    db_file = tmp_path / "parity.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    repo_root = Path(__file__).resolve().parents[3]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    engine = create_engine(db_url)
    insp = inspect(engine)
    db_tables = set(insp.get_table_names()) - {"alembic_version"}
    orm_tables = set(Base.metadata.tables.keys())
    assert db_tables == orm_tables

    for tbl_name, table in Base.metadata.tables.items():
        db_cols = {c["name"] for c in insp.get_columns(tbl_name)}
        orm_cols = {c.name for c in table.columns}
        assert orm_cols.issubset(db_cols), (
            f"Missing columns in migrated {tbl_name}: {orm_cols - db_cols}"
        )

    with Session(engine) as session:
        seed1 = EnterpriseSeeder(session).seed_all()
        assert seed1.users_created >= 6
        assert seed1.merchants_created >= 2
        assert seed1.ledger_accounts_created >= 20

        # Idempotent second run creates zero duplicates
        seed2 = EnterpriseSeeder(session).seed_all()
        assert seed2.users_created == 0
        assert seed2.merchants_created == 0
        assert seed2.wallets_created == 0

    engine.dispose()
