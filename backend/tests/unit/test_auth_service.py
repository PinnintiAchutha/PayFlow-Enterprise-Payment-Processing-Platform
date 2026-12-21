"""Unit tests for AuthService registration, lockout, token rotation, and logout."""

import pytest
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Environment, UserRole
from app.core.exceptions import (
    AccountLockedError,
    AuthenticationError,
    AuthorizationError,
    ConflictError,
)
from app.schemas.auth import ChangePasswordRequest, LoginRequest, RegisterRequest
from app.services.auth_service import AuthService


def _fast_test_settings() -> Settings:
    return Settings(
        environment=Environment.TESTING,
        database_url="sqlite:///:memory:",
        secret_key="test-secret-key-for-payflow-suite-min-32-chars",
        bcrypt_rounds=4,
        max_failed_login_attempts=3,
        account_lockout_minutes=15,
    )


def test_register_verify_and_block_admin_self_register(db_session: Session) -> None:
    """Registration creates user + session + verification token and blocks admin self-signup."""
    svc = AuthService(db_session, settings=_fast_test_settings())

    with pytest.raises(AuthorizationError):
        svc.register_user(
            RegisterRequest(
                email="hacker@example.com",
                username="hacker",
                password="ValidPass!2026",
                full_name="Nope",
                account_type=UserRole.ADMIN,
            )
        )

    user, tokens = svc.register_user(
        RegisterRequest(
            email="Alice@Example.com",
            username="AliceDev",
            password="ValidPass!2026",
            full_name="Alice Developer",
            account_type=UserRole.CUSTOMER,
        )
    )
    assert user.email == "alice@example.com"
    assert user.is_verified is False
    assert tokens.verification_token is not None

    verified = svc.verify_account(tokens.verification_token)
    assert verified.is_verified is True

    with pytest.raises(ConflictError):
        svc.register_user(
            RegisterRequest(
                email="alice@example.com",
                username="alice2",
                password="ValidPass!2026",
                full_name="Dup",
            )
        )


def test_login_lockout_and_refresh_replay_detection(db_session: Session) -> None:
    """Failed logins trigger temporary lockout and refresh replay revokes the session."""
    svc = AuthService(db_session, settings=_fast_test_settings())
    _, initial_tokens = svc.register_user(
        RegisterRequest(
            email="bob@example.com",
            username="bobuser",
            password="ValidPass!2026",
            full_name="Bob User",
        )
    )

    # Rotate refresh token once
    rotated = svc.refresh_session(initial_tokens.refresh_token)
    assert rotated.refresh_token != initial_tokens.refresh_token

    # Replaying the old refresh token revokes the session
    with pytest.raises(AuthenticationError):
        svc.refresh_session(initial_tokens.refresh_token)
    with pytest.raises(AuthenticationError):
        svc.refresh_session(rotated.refresh_token)

    # Trigger lockout after 3 bad passwords
    for _ in range(3):
        with pytest.raises(AuthenticationError):
            svc.login(LoginRequest(email_or_username="bob@example.com", password="WrongPassword!1"))

    with pytest.raises(AccountLockedError):
        svc.login(LoginRequest(email_or_username="bob@example.com", password="ValidPass!2026"))


def test_change_password_and_logout(db_session: Session) -> None:
    """Changing password revokes existing sessions and allows login with new password."""
    svc = AuthService(db_session, settings=_fast_test_settings())
    user, tokens = svc.register_user(
        RegisterRequest(
            email="carol@example.com",
            username="carol",
            password="OldPassword!2026",
            full_name="Carol User",
        )
    )
    svc.change_password(
        user,
        ChangePasswordRequest(
            current_password="OldPassword!2026",
            new_password="NewPassword!2026",
        ),
    )

    with pytest.raises(AuthenticationError):
        svc.refresh_session(tokens.refresh_token)

    logged_user, new_tokens = svc.login(
        LoginRequest(email_or_username="carol", password="NewPassword!2026")
    )
    assert logged_user.id == user.id
    svc.logout(new_tokens.session_id, user.id)
    with pytest.raises(AuthenticationError):
        svc.refresh_session(new_tokens.refresh_token)
