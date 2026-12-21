"""Unit tests for password hashing, JWT tokens, and RBAC permissions."""

from datetime import timedelta

import pytest

from app.core.constants import UserRole
from app.core.exceptions import AuthenticationError, ValidationError
from app.security.jwt import (
    _encode_jwt,
    create_access_token,
    create_refresh_token,
    create_verification_token,
    decode_token,
)
from app.security.passwords import hash_password, validate_password_strength, verify_password
from app.security.rbac import PermissionCode, resolve_permissions_for_roles, role_has_permission


def test_password_strength_and_bcrypt_verification() -> None:
    """Passwords must meet complexity policy and verify with bcrypt."""
    with pytest.raises(ValidationError):
        validate_password_strength("short")
    with pytest.raises(ValidationError):
        validate_password_strength("alllowercase123!")
    with pytest.raises(ValidationError):
        validate_password_strength("NoDigitsHere!!")

    hashed = hash_password("StrongPass!2026", rounds=4)
    assert hashed != "StrongPass!2026"
    assert verify_password("StrongPass!2026", hashed) is True
    assert verify_password("WrongPass!2026", hashed) is False


def test_jwt_access_refresh_and_verification_tokens() -> None:
    """JWT creation and validation enforce signature, expiry, and token type."""
    access_jwt, access_jti, _ = create_access_token(
        user_id="usr_1",
        session_id="ses_1",
        roles=["customer"],
        permissions=["payments:initiate"],
    )
    decoded = decode_token(access_jwt, expected_type="access")
    assert decoded.sub == "usr_1"
    assert decoded.jti == access_jti
    assert decoded.session_id == "ses_1"
    assert "payments:initiate" in decoded.permissions

    refresh_jwt, _, _ = create_refresh_token(user_id="usr_1", session_id="ses_1")
    with pytest.raises(AuthenticationError):
        decode_token(refresh_jwt, expected_type="access")

    verify_jwt, _, _ = create_verification_token(user_id="usr_1")
    assert decode_token(verify_jwt, expected_type="verification").sub == "usr_1"


def test_expired_jwt_rejected() -> None:
    """Expired JWTs must raise AuthenticationError."""
    expired_token, _, _ = _encode_jwt(
        subject="usr_expired",
        token_type="access",
        expires_delta=timedelta(seconds=-5),
    )
    with pytest.raises(AuthenticationError):
        decode_token(expired_token, expected_type="access")


def test_rbac_permission_matrix() -> None:
    """RBAC permissions match expected enterprise separation of duties."""
    assert role_has_permission(UserRole.SUPER_ADMIN, PermissionCode.LEDGER_ADJUST) is True
    assert role_has_permission(UserRole.ADMIN, PermissionCode.LEDGER_ADJUST) is False
    assert role_has_permission(UserRole.AUDITOR, PermissionCode.AUDIT_READ) is True
    assert role_has_permission(UserRole.AUDITOR, PermissionCode.PAYMENTS_INITIATE) is False

    perms = resolve_permissions_for_roles([UserRole.CUSTOMER.value, "unknown_role"])
    assert PermissionCode.WALLETS_TRANSACT.value in perms
    assert PermissionCode.ADMIN_DASHBOARD.value not in perms
