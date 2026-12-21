"""Unit tests for FinancialStatementGenerator and AccountingInvariantVerifier."""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import Currency, UserRole
from app.core.identifiers import generate_reference
from app.ledger.invariants import AccountingInvariantVerifier
from app.ledger.statements import FinancialStatementGenerator
from app.models.auth import User
from app.models.finance_compliance import LedgerAccount
from app.schemas.wallets import WalletCreateRequest, WalletOperationRequest
from app.security.passwords import hash_password
from app.services.ledger_service import LedgerService
from app.wallets.service import WalletService


def test_balance_sheet_income_statement_and_invariant_verifier(db_session: Session) -> None:
    suffix = generate_reference("fs")
    user = User(
        email=f"fs_{suffix}@example.com",
        username=f"fs_{suffix}",
        password_hash=hash_password("LedgerStmt!2026"),
        full_name="Ledger User",
        is_active=True,
        is_verified=True,
    )
    db_session.add(user)
    db_session.flush()

    ledger = LedgerService(db_session)
    ledger.record_payment_capture_journal(
        payment_reference="pay_fs_1",
        gross_amount=Decimal("200.00"),
        fee_amount=Decimal("5.30"),
        net_amount=Decimal("194.70"),
        currency=Currency.USD,
        commit=False,
    )
    ledger.record_settlement_payout_journal(
        settlement_reference="stl_fs_1",
        payout_amount=Decimal("194.70"),
        currency=Currency.USD,
        commit=False,
    )

    wallet_svc = WalletService(db_session)
    roles = frozenset({UserRole.CUSTOMER.value})
    w = wallet_svc.create_wallet(
        owner_user_id=user.id,
        actor_roles=roles,
        payload=WalletCreateRequest(currency=Currency.USD),
    )
    wallet_svc.credit_wallet(
        w.id,
        WalletOperationRequest(amount=Decimal("150.00"), description="Topup"),
        actor_id=user.id,
        actor_roles=roles,
        commit=False,
    )
    wallet_svc.debit_wallet(
        w.id,
        WalletOperationRequest(amount=Decimal("40.00"), description="Spend"),
        actor_id=user.id,
        actor_roles=roles,
        commit=False,
    )

    gen = FinancialStatementGenerator(db_session)
    income = gen.generate_income_statement(Currency.USD)
    assert income.total_revenue == Decimal("5.30")
    assert income.net_income == Decimal("5.30")

    bs = gen.generate_balance_sheet(Currency.USD)
    assert bs.is_balanced is True
    assert bs.total_assets == bs.total_liabilities + bs.total_equity_including_income

    verifier = AccountingInvariantVerifier(db_session)
    clean_report = verifier.verify_all()
    assert clean_report.all_passed is True
    assert clean_report.checked_journal_batches == 2
    assert clean_report.checked_wallets == 1

    # Inject synthetic balance corruption -> verifier catches drift cleanly
    acct = db_session.query(LedgerAccount).first()
    assert acct is not None
    acct.balance += Decimal("1.00")
    db_session.flush()

    corrupted = verifier.verify_all()
    assert corrupted.all_passed is False
    assert any("balance drift" in v for v in corrupted.violations)
