"""Negative-path and edge-case unit tests across PayFlow core application services."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Currency, MerchantStatus, UserRole
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    ValidationError,
)
from app.core.seeder import EnterpriseSeeder
from app.merchants.service import MerchantService
from app.schemas.auth import LoginRequest, RegisterRequest
from app.schemas.users_merchants import (
    APIClientCreateRequest,
    CustomerProfileUpdateRequest,
    MerchantRegisterRequest,
    MerchantUpdateRequest,
    MerchantVerificationDecisionRequest,
    MerchantVerificationSubmitRequest,
    UserProfileUpdateRequest,
)
from app.services.api_client_service import APIClientService
from app.services.auth_service import AuthService
from app.services.dashboard_service import DashboardService
from app.services.user_service import UserProfileService


def test_user_profile_service_customer_provisioning_and_deactivation_guard(
    db_session: Session, test_settings: Settings
) -> None:
    """Verify profile mutations, auto-created customer row, search & self-deactivation block."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    admin, _ = auth.register_user(
        RegisterRequest(
            email="svc_admin@example.com",
            username="svc_admin",
            password="AdminPass!2026",
            full_name="SVC Admin",
        )
    )
    user, tokens = auth.register_user(
        RegisterRequest(
            email="svc_user@example.com",
            username="svc_user",
            password="UserPass!2026",
            full_name="Old Name",
        )
    )
    user_svc = UserProfileService(db_session)

    updated = user_svc.update_own_profile(
        user, UserProfileUpdateRequest(full_name="Updated Name", phone="  +1-555-0100  ")
    )
    assert updated.full_name == "Updated Name"
    assert updated.phone == "+1-555-0100"

    # First call auto-creates Customer row, second updates billing metadata cleanly
    cust = user_svc.update_customer_profile(
        user,
        CustomerProfileUpdateRequest(
            country_code="GB",
            default_currency=Currency.GBP,
            billing_city="London",
            billing_postal_code="SW1A 1AA",
        ),
    )
    assert cust.country_code == "GB"
    assert cust.default_currency == "GBP"
    assert cust.billing_city == "London"

    found, total = user_svc.list_users(search="Updated Name", is_active=True)
    assert total == 1 and found[0].id == user.id

    # Admin cannot deactivate self
    with pytest.raises(ConflictError, match="deactivate their own"):
        user_svc.set_user_active_status(
            target_user_id=admin.id, is_active=False, actor_id=admin.id
        )

    # Deactivating target user revokes their active sessions cleanly
    deactivated = user_svc.set_user_active_status(
        target_user_id=user.id, is_active=False, actor_id=admin.id
    )
    assert deactivated.is_active is False
    assert auth.sessions.get_active_by_id(tokens.session_id) is None

    # Reactivating allows subsequent login
    user_svc.set_user_active_status(
        target_user_id=user.id, is_active=True, actor_id=admin.id
    )
    logged_user, _ = auth.login(
        LoginRequest(email_or_username="svc_user", password="UserPass!2026")
    )
    assert logged_user.id == user.id


def test_api_client_service_scope_expiry_and_ownership_guards(
    db_session: Session, test_settings: Settings
) -> None:
    """Verify invalid scope rejection, non-owner 403 block, expiration & revoked rotation."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    m1, _ = auth.register_user(
        RegisterRequest(
            email="api_m1@example.com",
            username="api_m1",
            password="MerchPass!2026",
            full_name="API Merchant 1",
            account_type="merchant",
        )
    )
    m2, _ = auth.register_user(
        RegisterRequest(
            email="api_m2@example.com",
            username="api_m2",
            password="MerchPass!2026",
            full_name="API Merchant 2",
            account_type="merchant",
        )
    )
    merch_svc = MerchantService(db_session)
    merch1 = merch_svc.register_merchant(
        m1.id,
        MerchantRegisterRequest(
            business_name="KeyShop",
            legal_name="KeyShop LLC",
            registration_number="REG-API-KEY-1",
            business_category="saas",
            support_email="ops@keyshop.example.com",
            country_code="US",
        ),
    )

    api_svc = APIClientService(db_session)

    # Empty or unsupported scopes rejected
    with pytest.raises(ValidationError, match="At least one"):
        api_svc.create_client(
            owner_user_id=m1.id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
            payload=APIClientCreateRequest(client_name="Bad Scopes", scopes=[]),
        )
    with pytest.raises(ValidationError, match="Unsupported"):
        api_svc.create_client(
            owner_user_id=m1.id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
            payload=APIClientCreateRequest(
                client_name="Wildcard Probe", scopes=["nuclear:launch"]
            ),
        )

    # Non-owner cannot bind API client to another user's merchant
    with pytest.raises(AuthorizationError, match="do not own"):
        api_svc.create_client(
            owner_user_id=m2.id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
            payload=APIClientCreateRequest(
                client_name="Hijack Client",
                merchant_id=merch1.id,
                scopes=["payments:read"],
            ),
        )

    created = api_svc.create_client(
        owner_user_id=m1.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
        payload=APIClientCreateRequest(
            client_name="Valid Key",
            merchant_id=merch1.id,
            scopes=["payments:read", "reports:read"],
        ),
    )
    assert api_svc.authenticate_raw_key(created.raw_api_key).id == created.id

    # Expired key rejected cleanly
    row = api_svc.clients.get_or_404(created.id, resource_name="APIClient")
    row.expires_at = datetime.now(UTC) - timedelta(seconds=5)
    api_svc.clients.save(row)
    db_session.commit()
    with pytest.raises(AuthenticationError, match="expired"):
        api_svc.authenticate_raw_key(created.raw_api_key)

    # Other merchant cannot revoke or rotate m1's key
    with pytest.raises(AuthorizationError):
        api_svc.revoke_client(
            client_id=created.id,
            owner_user_id=m2.id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
        )

    # Revoking prevents rotation
    api_svc.revoke_client(
        client_id=created.id,
        owner_user_id=m1.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    with pytest.raises(ValidationError, match="already revoked"):
        api_svc.rotate_key(
            client_id=created.id,
            owner_user_id=m1.id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
        )


def test_merchant_verification_rejection_request_info_suspend_and_reapply(
    db_session: Session, test_settings: Settings
) -> None:
    """Walk all KYB branches: request_info -> submit -> reject -> resubmit -> approve -> suspend."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    admin, _ = auth.register_user(
        RegisterRequest(
            email="kyb_admin@example.com",
            username="kyb_admin",
            password="AdminPass!2026",
            full_name="KYB Admin",
        )
    )
    m_user, _ = auth.register_user(
        RegisterRequest(
            email="kyb_merch@example.com",
            username="kyb_merch",
            password="MerchPass!2026",
            full_name="KYB Merchant",
        )
    )
    other_user, _ = auth.register_user(
        RegisterRequest(
            email="kyb_other@example.com",
            username="kyb_other",
            password="MerchPass!2026",
            full_name="Other Merchant",
        )
    )

    svc = MerchantService(db_session)
    merchant = svc.register_merchant(
        m_user.id,
        MerchantRegisterRequest(
            business_name="KYB Flow Co",
            legal_name="KYB Flow LLC",
            registration_number="REG-KYB-777",
            business_category="retail",
            support_email="kyb@flow.example.com",
            simulated_payout_account="US99ACCT11223344",
        ),
    )

    # Duplicate registration number conflict
    with pytest.raises(ConflictError, match="registration number"):
        svc.register_merchant(
            m_user.id,
            MerchantRegisterRequest(
                business_name="KYB Clone",
                legal_name="KYB Clone LLC",
                registration_number="REG-KYB-777",
                business_category="retail",
                support_email="kyb2@flow.example.com",
            ),
        )

    # Missing tax confirmation blocked
    with pytest.raises(ValidationError, match="must be confirmed"):
        svc.submit_for_verification(
            merchant.id,
            MerchantVerificationSubmitRequest(documents_confirmed=True, tax_id_confirmed=False),
            actor_id=m_user.id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
        )

    # Other user cannot update or inspect private merchant profile
    with pytest.raises(AuthorizationError):
        svc.get_merchant(
            merchant.id,
            actor_id=other_user.id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
        )

    svc.update_merchant(
        merchant.id,
        MerchantUpdateRequest(business_name="KYB Flow Revised", settlement_schedule="weekly"),
        actor_id=m_user.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )

    # Approve while pending_verification rejected (must be under_review or suspended)
    with pytest.raises(ConflictError, match="under review"):
        svc.review_verification(
            merchant.id,
            MerchantVerificationDecisionRequest(decision="approve", notes="Too early"),
            reviewer_id=admin.id,
        )

    # Submit -> reject -> resubmit -> approve with custom fee -> suspend -> request_info
    svc.submit_for_verification(
        merchant.id,
        MerchantVerificationSubmitRequest(notes="Initial docs"),
        actor_id=m_user.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    with pytest.raises(ValidationError, match="Rejection notes"):
        svc.review_verification(
            merchant.id,
            MerchantVerificationDecisionRequest(decision="reject"),
            reviewer_id=admin.id,
        )

    rejected, _ = svc.review_verification(
        merchant.id,
        MerchantVerificationDecisionRequest(decision="reject", notes="Blur scan"),
        reviewer_id=admin.id,
    )
    assert rejected.status == MerchantStatus.REJECTED.value

    svc.submit_for_verification(
        merchant.id,
        MerchantVerificationSubmitRequest(notes="Clear scan uploaded"),
        actor_id=m_user.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    approved, _ = svc.review_verification(
        merchant.id,
        MerchantVerificationDecisionRequest(
            decision="approve",
            notes="Verified clean",
            custom_fee_rate=Decimal("0.0190"),
            custom_fixed_fee=Decimal("0.20"),
        ),
        reviewer_id=admin.id,
    )
    assert approved.status == MerchantStatus.VERIFIED.value
    assert approved.custom_fee_rate == Decimal("0.0190")
    resp = svc.to_merchant_response(approved)
    assert resp.simulated_payout_account_masked is not None
    assert resp.simulated_payout_account_masked.endswith("3344")

    suspended, _ = svc.review_verification(
        merchant.id,
        MerchantVerificationDecisionRequest(decision="suspend", notes="Periodic risk hold"),
        reviewer_id=admin.id,
    )
    assert suspended.status == MerchantStatus.SUSPENDED.value

    req_info, _ = svc.review_verification(
        merchant.id,
        MerchantVerificationDecisionRequest(decision="request_info", notes="Need updated filing"),
        reviewer_id=admin.id,
    )
    assert req_info.status == MerchantStatus.PENDING_VERIFICATION.value

    # DashboardService cross-merchant guard check
    dash = DashboardService(db_session)
    with pytest.raises(AuthorizationError):
        dash.get_merchant_dashboard(
            owner_user_id=other_user.id,
            merchant_id=merchant.id,
            is_privileged_viewer=False,
        )
