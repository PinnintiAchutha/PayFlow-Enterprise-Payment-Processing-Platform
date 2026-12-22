"""Deep security boundary unit tests for JWT, passwords, RBAC matrix, and API clients."""

from datetime import timedelta

import jwt as pyjwt
import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Environment, UserRole
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ValidationError,
)
from app.core.seeder import EnterpriseSeeder
from app.schemas.auth import RegisterRequest
from app.schemas.users_merchants import APIClientCreateRequest
from app.security.jwt import (
    _encode_jwt,
    create_access_token,
    create_refresh_token,
    create_verification_token,
    decode_token,
)
from app.security.passwords import hash_password, validate_password_strength, verify_password
from app.security.rbac import DEFAULT_ROLE_PERMISSIONS, PermissionCode
from app.services.api_client_service import APIClientService
from app.services.auth_service import AuthService


def _sec_settings() -> Settings:
    return Settings(
        environment=Environment.TESTING,
        database_url="sqlite:///:memory:",
        secret_key="security-boundary-test-secret-key-at-least-32-chars",
        access_token_expire_minutes=15,
        refresh_token_expire_days=7,
    )


def test_jwt_lifecycle_expired_tampered_and_type_confusion_guards() -> None:
    """Verify JWT signing, expected_type guards, expiry enforcement, and signature rejection."""
    cfg = _sec_settings()
    acc, acc_jti, _ = create_access_token(
        user_id="usr_1",
        session_id="ses_1",
        roles=[UserRole.CUSTOMER.value],
        permissions=[PermissionCode.PAYMENTS_READ.value],
        settings=cfg,
    )
    decoded = decode_token(acc, expected_type="access", settings=cfg)
    assert decoded.sub == "usr_1"
    assert decoded.jti == acc_jti
    assert decoded.session_id == "ses_1"
    assert PermissionCode.PAYMENTS_READ.value in decoded.permissions

    ref, _, _ = create_refresh_token(user_id="usr_1", session_id="ses_1", settings=cfg)
    ver, _, _ = create_verification_token(user_id="usr_1", expires_hours=2, settings=cfg)
    assert decode_token(ver, expected_type="verification", settings=cfg).sub == "usr_1"

    # Token type confusion blocked cleanly
    with pytest.raises(AuthenticationError):
        decode_token(ref, expected_type="access", settings=cfg)
    with pytest.raises(AuthenticationError):
        decode_token(acc, expected_type="refresh", settings=cfg)

    # Expired token rejected cleanly
    expired_tok, _, _ = _encode_jwt(
        subject="usr_1",
        token_type="access",
        expires_delta=timedelta(minutes=-5),
        settings=cfg,
    )
    with pytest.raises(AuthenticationError):
        decode_token(expired_tok, expected_type="access", settings=cfg)

    # Alg=none forged token rejected cleanly
    forged = pyjwt.encode({"sub": "usr_1", "jti": "fake", "type": "access"}, "", algorithm="none")
    with pytest.raises(AuthenticationError):
        decode_token(forged, settings=cfg)


def test_password_complexity_and_bcrypt_verification_edges() -> None:
    """Enforce password complexity rules and bcrypt mismatch / malformed hash safety."""
    weak_passwords = [
        "Short1!",
        "alllowercase123!",
        "ALLUPPERCASE123!",
        "NoDigitsHere!@#",
        "NoSpecialChars123",
        "A" * 130 + "a1!",
    ]
    for pwd in weak_passwords:
        with pytest.raises(ValidationError):
            validate_password_strength(pwd)

    hashed = hash_password("StrongVault!2026", rounds=4)
    assert hashed.startswith("$2")
    assert verify_password("StrongVault!2026", hashed) is True
    assert verify_password("WrongPassword!2026", hashed) is False
    assert verify_password("", hashed) is False
    assert verify_password("StrongVault!2026", "not-a-valid-bcrypt-hash") is False


def test_rbac_permission_matrix_least_privilege_invariants() -> None:
    """Verify SuperAdmin holds all permissions while restricted roles lack sensitive privileges."""
    super_perms = DEFAULT_ROLE_PERMISSIONS[UserRole.SUPER_ADMIN]
    assert super_perms == frozenset(p.value for p in PermissionCode)

    cust_perms = DEFAULT_ROLE_PERMISSIONS[UserRole.CUSTOMER]
    assert PermissionCode.PAYMENTS_INITIATE.value in cust_perms
    assert PermissionCode.ADMIN_DASHBOARD.value not in cust_perms
    assert PermissionCode.LEDGER_ADJUST.value not in cust_perms
    assert PermissionCode.MERCHANTS_VERIFY.value not in cust_perms

    auditor_perms = DEFAULT_ROLE_PERMISSIONS[UserRole.AUDITOR]
    assert PermissionCode.AUDIT_READ.value in auditor_perms
    assert PermissionCode.LEDGER_READ.value in auditor_perms
    assert PermissionCode.PAYMENTS_INITIATE.value not in auditor_perms
    assert PermissionCode.SETTLEMENTS_EXECUTE.value not in auditor_perms


def test_api_client_service_creation_scope_validation_and_revocation(
    db_session: Session,
    test_settings: Settings,
) -> None:
    """Exercise API client key hashing, scope whitelist validation, ownership & revocation."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    owner, _ = auth.register_user(
        RegisterRequest(
            email="apidev1@example.com",
            username="apidev1",
            password="DevPassword!2026",
            full_name="API Dev 1",
        )
    )
    other, _ = auth.register_user(
        RegisterRequest(
            email="apidev2@example.com",
            username="apidev2",
            password="DevPassword!2026",
            full_name="API Dev 2",
        )
    )
    svc = APIClientService(db_session)

    with pytest.raises(ValidationError):
        svc.create_client(
            owner_user_id=owner.id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
            payload=APIClientCreateRequest(
                client_name="Bad Scope App",
                scopes=["nonexistent:admin:root"],
            ),
        )

    created = svc.create_client(
        owner_user_id=owner.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
        payload=APIClientCreateRequest(
            client_name="Checkout Integration",
            scopes=["payments:read", "payments:initiate"],
            expires_in_days=30,
        ),
    )
    assert created.raw_api_key.startswith("pf_sim_")
    assert created.client_name == "Checkout Integration"

    rotated = svc.rotate_key(
        client_id=created.id,
        owner_user_id=owner.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    assert rotated.raw_api_key != created.raw_api_key
    assert svc.authenticate_raw_key(rotated.raw_api_key).id == created.id

    # Cross-user revocation denied cleanly
    with pytest.raises(AuthorizationError):
        svc.revoke_client(
            client_id=created.id,
            owner_user_id=other.id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
        )

    revoked = svc.revoke_client(
        client_id=created.id,
        owner_user_id=owner.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    assert revoked.is_active is False

    # Authenticate with revoked API key fails cleanly
    with pytest.raises(AuthenticationError):
        svc.authenticate_raw_key(rotated.raw_api_key)
