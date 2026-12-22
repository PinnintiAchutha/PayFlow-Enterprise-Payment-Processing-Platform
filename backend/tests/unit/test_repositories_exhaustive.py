"""Exhaustive repository data-access, query filtering, and concurrency unit tests."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import (
    Currency,
    NotificationChannel,
    NotificationStatus,
    UserRole,
)
from app.core.exceptions import ConflictError, InsufficientFundsError, NotFoundError
from app.core.identifiers import generate_reference
from app.core.seeder import EnterpriseSeeder
from app.models.finance_compliance import APIUsageLog, Notification
from app.models.payments_wallets import WalletTransaction
from app.models.users_merchants import APIClient, Merchant
from app.repositories.audit import APIUsageLogRepository, AuditLogRepository
from app.repositories.auth import RoleRepository, UserRepository, UserSessionRepository
from app.repositories.fraud import FraudAlertRepository
from app.repositories.notifications import NotificationRepository
from app.repositories.payments import (
    PaymentRepository,
    RefundRepository,
    TransactionRepository,
)
from app.repositories.users_merchants import (
    APIClientRepository,
    CustomerRepository,
    MerchantRepository,
    MerchantVerificationReviewRepository,
)
from app.repositories.wallets import WalletRepository, WalletTransactionRepository
from app.schemas.auth import LoginRequest, RegisterRequest
from app.services.auth_service import AuthService


def test_user_role_and_session_repositories_full_lifecycle(
    db_session: Session, test_settings: Settings
) -> None:
    """Exercise UserRepository, RoleRepository, and UserSessionRepository lookups & revokes."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    user, tokens = auth.register_user(
        RegisterRequest(
            email="Repo.User@Example.com",
            username="RepoUser99",
            password="RepoPass!2026",
            full_name="Repo Tester",
        )
    )
    _, t2 = auth.login(
        LoginRequest(email_or_username="REPOUSER99", password="RepoPass!2026")
    )

    user_repo = UserRepository(db_session)
    role_repo = RoleRepository(db_session)
    sess_repo = UserSessionRepository(db_session)

    # Case-insensitive normalization lookups
    by_email = user_repo.get_by_email("repo.user@example.com")
    assert by_email is not None and by_email.id == user.id
    by_uname = user_repo.get_by_username(" repouser99 ")
    assert by_uname is not None and by_uname.id == user.id
    by_ident = user_repo.get_by_identifier("REPO.USER@EXAMPLE.COM")
    assert by_ident is not None and by_ident.id == user.id
    with_roles = user_repo.get_with_roles(user.id)
    assert with_roles is not None and len(with_roles.role_assignments) >= 1

    # Soft delete hides user from active BaseRepository lookups
    user_repo.soft_delete(user)
    assert user_repo.get_by_email("repo.user@example.com") is None
    with pytest.raises(NotFoundError):
        user_repo.get_or_404(user.id, resource_name="User")

    # Role permission idempotent binding
    aud_role = role_repo.get_by_name(UserRole.AUDITOR.value)
    perm = role_repo.get_permission_by_code("audit:read")
    assert aud_role is not None and perm is not None
    role_repo.ensure_role_permission(aud_role, perm)
    role_repo.assign_role_to_user(user=user, role=aud_role, assigned_by=user.id)

    # Active session fetch + individual revoke + bulk revoke
    active_sess = sess_repo.get_active_by_id(t2.session_id)
    assert active_sess is not None
    sess_repo.revoke_session(active_sess)
    assert sess_repo.get_active_by_id(t2.session_id) is None

    all_sessions = sess_repo.list_for_user(user.id)
    assert len(all_sessions) == 2
    revoked_remaining = sess_repo.revoke_all_for_user(user.id)
    assert revoked_remaining == 1
    assert tokens.session_id != t2.session_id


def test_customer_merchant_reviews_and_api_client_repositories(
    db_session: Session, test_settings: Settings
) -> None:
    """Verify Customer, Merchant, VerificationReview, and APIClient queries & soft deletes."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    cust_repo = CustomerRepository(db_session)
    merch_repo = MerchantRepository(db_session)
    rev_repo = MerchantVerificationReviewRepository(db_session)
    api_repo = APIClientRepository(db_session)

    buyer = UserRepository(db_session).get_by_username("alice_buyer")
    assert buyer is not None
    cust = cust_repo.get_by_user_id(buyer.id)
    assert cust is not None
    by_code = cust_repo.get_by_code(cust.customer_code)
    assert by_code is not None and by_code.id == cust.id

    merch_rows, total = merch_repo.search_merchants(query="Nova", category="ecommerce")
    assert total >= 1
    nova = merch_rows[0]
    assert merch_repo.get_by_code(nova.merchant_code) is not None
    assert merch_repo.get_by_registration_number(nova.registration_number) is not None
    assert len(merch_repo.list_by_owner(nova.owner_user_id)) >= 1

    # Soft delete customer profile
    cust_repo.soft_delete(cust)
    assert cust_repo.get_by_user_id(buyer.id) is None
    assert isinstance(rev_repo.list_for_merchant(nova.id), list)

    # Create & query active vs revoked API client
    key_hash = "f" * 64
    client_row = APIClient(
        owner_user_id=nova.owner_user_id,
        merchant_id=nova.id,
        client_name="Repo API App",
        key_prefix="pf_sim_repochk",
        key_hash=key_hash,
        scopes_json='["payments:read"]',
        rate_limit_per_minute=200,
        is_active=True,
    )
    api_repo.create(client_row)
    assert api_repo.get_active_by_hash(key_hash) is not None
    assert len(api_repo.list_for_owner(nova.owner_user_id)) >= 1

    client_row.is_active = False
    api_repo.save(client_row)
    assert api_repo.get_active_by_hash(key_hash) is None


def test_wallet_repository_atomic_optimistic_lock_and_debit_aggregation(
    db_session: Session, test_settings: Settings
) -> None:
    """Exercise WalletRepository version-conflict detection & WalletTransaction sums."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    w_repo = WalletRepository(db_session)
    wtx_repo = WalletTransactionRepository(db_session)

    buyer = UserRepository(db_session).get_by_username("alice_buyer")
    assert buyer is not None
    wallet = w_repo.get_by_owner_currency_type(
        owner_user_id=buyer.id,
        currency=Currency.USD.value,
        wallet_type="customer",
    )
    assert wallet is not None
    assert w_repo.get_by_reference(wallet.wallet_reference) is not None

    # Optimistic balance credit succeeds and bumps version
    initial_version = wallet.version
    w_repo.atomic_adjust_balance(wallet=wallet, delta=Decimal("100.0000"))
    assert wallet.version == initial_version + 1

    # Overdraft attempt rejected safely without mutating version
    with pytest.raises(InsufficientFundsError):
        w_repo.atomic_adjust_balance(wallet=wallet, delta=Decimal("-999999.0000"))

    # Stale version triggers optimistic lock ConflictError
    stale_version = wallet.version - 1
    wallet.version = stale_version
    with pytest.raises(ConflictError, match="Concurrent"):
        w_repo.atomic_adjust_balance(wallet=wallet, delta=Decimal("5.0000"))
    db_session.refresh(wallet)

    # WalletTransaction sum_debits_since & pagination
    t0 = datetime.now(UTC) - timedelta(minutes=1)
    wtx_repo.create(
        WalletTransaction(
            wallet_id=wallet.id,
            reference=generate_reference("wtx"),
            operation_type="debit",
            amount=Decimal("42.5000"),
            currency=Currency.USD.value,
            balance_before=wallet.available_balance,
            balance_after=wallet.available_balance - Decimal("42.5000"),
            description="Repo debit sum check",
        )
    )
    db_session.flush()
    assert wtx_repo.sum_debits_since(wallet.id, since=t0) >= Decimal("42.5000")
    tx_rows, tx_total = wtx_repo.list_for_wallet(wallet.id, offset=0, limit=10)
    assert tx_total >= 1 and len(tx_rows) >= 1


def test_payment_transaction_refund_fraud_notification_and_audit_repositories(
    db_session: Session, test_settings: Settings
) -> None:
    """Exercise filters across Payment, Transaction, Refund, Fraud, Notification & Audit repos."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    user_repo = UserRepository(db_session)
    buyer = user_repo.get_by_username("alice_buyer")
    merch = db_session.query(Merchant).first()
    assert buyer is not None and merch is not None

    pay_repo = PaymentRepository(db_session)
    tx_repo = TransactionRepository(db_session)
    ref_repo = RefundRepository(db_session)
    fraud_repo = FraudAlertRepository(db_session)
    notif_repo = NotificationRepository(db_session)
    audit_repo = AuditLogRepository(db_session)
    usage_repo = APIUsageLogRepository(db_session)

    # Empty collections return zero counts cleanly
    assert pay_repo.search_payments(customer_user_id=buyer.id, currency="USD") == ([], 0)
    assert tx_repo.search_transactions(settled=False, reconciliation_status="pending") == ([], 0)
    assert ref_repo.total_refunded_for_payment("nonexistent_pay_id") == Decimal("0")
    assert fraud_repo.count_recent_customer_payments(buyer.id, datetime.now(UTC)) == 0
    assert fraud_repo.count_recent_customer_failures(buyer.id, datetime.now(UTC)) == 0
    assert fraud_repo.count_recent_customer_refunds(buyer.id, datetime.now(UTC)) == 0

    # Notification merchant + channel filters and mark_all_read
    n1 = notif_repo.create(
        Notification(
            user_id=buyer.id,
            merchant_id=merch.id,
            channel=NotificationChannel.IN_APP.value,
            category="payment_receipt",
            title="Test Receipt",
            message="Payment captured",
            status=NotificationStatus.UNREAD.value,
        )
    )
    assert n1.id is not None
    assert notif_repo.count_unread(buyer.id) == 1
    m_rows, m_tot = notif_repo.list_for_merchant(
        merchant_id=merch.id, status=NotificationStatus.UNREAD
    )
    assert m_tot == 1 and m_rows[0].id == n1.id

    ch_rows, ch_tot = notif_repo.list_for_user(
        user_id=buyer.id,
        channel=NotificationChannel.IN_APP,
        category="payment_receipt",
    )
    assert ch_tot == 1
    assert notif_repo.mark_all_read(buyer.id) == 1
    assert notif_repo.count_unread(buyer.id) == 0

    # APIUsageLog filtering and aggregation
    usage_repo.create(
        APIUsageLog(
            user_id=buyer.id,
            method="POST",
            path="/api/v1/payments",
            status_code=201,
            latency_ms=14,
            ip_address="10.0.0.1",
        )
    )
    usage_repo.create(
        APIUsageLog(
            user_id=buyer.id,
            method="GET",
            path="/api/v1/payments/missing",
            status_code=404,
            latency_ms=4,
            ip_address="10.0.0.1",
        )
    )
    db_session.flush()
    err_rows, err_tot = usage_repo.list_usage(min_status=400, path_prefix="/api/v1/payments")
    assert err_tot == 1 and err_rows[0].status_code == 404

    # AuditLogRepository search filters
    logs, log_tot = audit_repo.search_logs(actions=("auth.registered",), resource_type="user")
    assert isinstance(logs, list) and log_tot >= 0
