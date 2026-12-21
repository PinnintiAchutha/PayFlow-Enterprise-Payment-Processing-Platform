"""Authentication, session management, and RBAC orchestration service."""

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.audit.service import AuditService
from app.core.config import Settings, get_settings
from app.core.constants import UserRole
from app.core.exceptions import (
    AccountLockedError,
    AuthenticationError,
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.core.identifiers import generate_uuid
from app.models.auth import Permission, Role, User, UserSession
from app.repositories.auth import RoleRepository, UserRepository, UserSessionRepository
from app.schemas.auth import (
    AuthenticatedUserResponse,
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
    TokenPairResponse,
)
from app.security.jwt import (
    create_access_token,
    create_refresh_token,
    create_verification_token,
    decode_token,
)
from app.security.passwords import hash_password, verify_password
from app.security.rbac import (
    DEFAULT_ROLE_PERMISSIONS,
    PermissionCode,
    resolve_permissions_for_roles,
)
from app.services.base import BaseService

SELF_REGISTERABLE_ROLES = frozenset({UserRole.CUSTOMER, UserRole.MERCHANT})


class AuthService(BaseService):
    """Handles registration, login, lockout, JWT rotation, logout, and RBAC assignment."""

    def __init__(self, session: Session, settings: Settings | None = None) -> None:
        super().__init__(session)
        self.settings = settings or get_settings()
        self.users = UserRepository(session)
        self.roles = RoleRepository(session)
        self.sessions = UserSessionRepository(session)

    def seed_rbac(self) -> None:
        """Idempotently populate system roles, permissions, and default mappings."""
        perm_map: dict[str, Permission] = {}
        for perm_code in PermissionCode:
            existing = self.roles.get_permission_by_code(perm_code.value)
            if existing is None:
                module = perm_code.value.split(":", 1)[0]
                existing = Permission(
                    code=perm_code.value,
                    module=module,
                    description=f"Permission {perm_code.value}",
                )
                self.session.add(existing)
                self.session.flush()
            perm_map[perm_code.value] = existing

        for role_enum, perm_codes in DEFAULT_ROLE_PERMISSIONS.items():
            role = self.roles.get_by_name(role_enum.value)
            if role is None:
                role = Role(
                    name=role_enum.value,
                    description=f"System role: {role_enum.value}",
                    is_system=True,
                )
                self.session.add(role)
                self.session.flush()
            for code in perm_codes:
                if code in perm_map:
                    self.roles.ensure_role_permission(role, perm_map[code])
        self.session.flush()

    def _get_user_roles_and_perms(self, user: User) -> tuple[list[str], list[str]]:
        role_names = sorted({assignment.role.name for assignment in user.role_assignments})
        permissions = resolve_permissions_for_roles(role_names)
        return role_names, permissions

    def register_user(
        self,
        payload: RegisterRequest,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[User, TokenPairResponse]:
        """Register a new customer or merchant account and issue initial session tokens."""
        if payload.account_type not in SELF_REGISTERABLE_ROLES:
            raise AuthorizationError(
                "Self-registration is permitted only for customer or merchant accounts."
            )

        normalized_email = payload.email.strip().lower()
        normalized_username = payload.username.strip().lower()

        if self.users.get_by_email(normalized_email) is not None:
            raise ConflictError("An account with this email already exists.")
        if self.users.get_by_username(normalized_username) is not None:
            raise ConflictError("This username is already taken.")

        self.seed_rbac()
        password_hash = hash_password(payload.password, rounds=self.settings.bcrypt_rounds)
        user = User(
            email=normalized_email,
            username=normalized_username,
            password_hash=password_hash,
            full_name=payload.full_name.strip(),
            phone=payload.phone.strip() if payload.phone else None,
            is_active=True,
            is_verified=False,
        )
        self.users.create(user)

        role = self.roles.get_by_name(payload.account_type.value)
        if role is None:
            raise NotFoundError(f"Role '{payload.account_type.value}' is not configured.")
        self.roles.assign_role_to_user(user=user, role=role)
        self.session.refresh(user)

        verification_jwt, _, _ = create_verification_token(
            user_id=user.id,
            settings=self.settings,
        )
        tokens = self._create_session_and_tokens(
            user=user,
            ip_address=ip_address,
            user_agent=user_agent,
            verification_token=verification_jwt,
        )
        AuditService(self.session, settings=self.settings).record_event(
            action="auth.registered",
            resource_type="user",
            resource_id=user.id,
            actor_user_id=user.id,
            actor_role=payload.account_type.value,
            ip_address=ip_address,
            details={"username": user.username},
        )
        self.session.commit()
        return user, tokens

    def _create_session_and_tokens(
        self,
        *,
        user: User,
        ip_address: str | None,
        user_agent: str | None,
        verification_token: str | None = None,
    ) -> TokenPairResponse:
        roles, permissions = self._get_user_roles_and_perms(user)
        session_id = generate_uuid()
        refresh_jwt, refresh_jti, refresh_exp = create_refresh_token(
            user_id=user.id,
            session_id=session_id,
            settings=self.settings,
        )
        access_jwt, _, _ = create_access_token(
            user_id=user.id,
            session_id=session_id,
            roles=roles,
            permissions=permissions,
            settings=self.settings,
        )
        user_session = UserSession(
            id=session_id,
            user_id=user.id,
            refresh_jti=refresh_jti,
            ip_address=ip_address,
            user_agent=user_agent,
            expires_at=refresh_exp,
        )
        self.sessions.create(user_session)
        return TokenPairResponse(
            access_token=access_jwt,
            refresh_token=refresh_jwt,
            expires_in_seconds=self.settings.access_token_expire_minutes * 60,
            session_id=session_id,
            verification_token=verification_token,
        )

    def login(
        self,
        payload: LoginRequest,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> tuple[User, TokenPairResponse]:
        """Authenticate a user, enforcing lockout on repeated failures."""
        user = self.users.get_by_identifier(payload.email_or_username)
        if user is None:
            raise AuthenticationError("Invalid email/username or password.")

        if not user.is_active:
            raise AuthorizationError("User account is deactivated.")

        now = datetime.now(UTC)
        if user.is_locked(now):
            locked_until = user.locked_until.isoformat() if user.locked_until else None
            raise AccountLockedError(
                "Account is temporarily locked due to repeated failed login attempts.",
                details={"locked_until": locked_until},
            )

        if not verify_password(payload.password, user.password_hash):
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= self.settings.max_failed_login_attempts:
                user.locked_until = now + timedelta(minutes=self.settings.account_lockout_minutes)
            self.users.save(user)
            AuditService(self.session, settings=self.settings).record_event(
                action="auth.login_failed",
                resource_type="user",
                resource_id=user.id,
                actor_user_id=user.id,
                ip_address=ip_address,
                details={"failed_attempts": user.failed_login_attempts},
            )
            self.session.commit()
            raise AuthenticationError("Invalid email/username or password.")

        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_login_at = now
        user.last_login_ip = ip_address
        self.users.save(user)

        tokens = self._create_session_and_tokens(
            user=user,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        AuditService(self.session, settings=self.settings).record_event(
            action="auth.login_success",
            resource_type="user",
            resource_id=user.id,
            actor_user_id=user.id,
            ip_address=ip_address,
            details={"session_id": tokens.session_id},
        )
        self.session.commit()
        return user, tokens

    def refresh_session(self, refresh_token: str) -> TokenPairResponse:
        """Rotate refresh token and issue a fresh access/refresh token pair."""
        claims = decode_token(refresh_token, expected_type="refresh", settings=self.settings)
        if not claims.session_id:
            raise AuthenticationError("Refresh token missing session reference.")

        user_session = self.sessions.get_active_by_id(claims.session_id)
        if user_session is None:
            raise AuthenticationError("Session is expired or has been revoked.")

        if user_session.refresh_jti != claims.jti:
            # Refresh token replay detected -> revoke compromised session immediately.
            self.sessions.revoke_session(user_session)
            self.session.commit()
            raise AuthenticationError("Refresh token reuse detected; session revoked.")

        user = self.users.get_with_roles(claims.sub)
        if user is None or not user.is_active:
            raise AuthenticationError("User account is unavailable.")

        roles, permissions = self._get_user_roles_and_perms(user)
        new_refresh_jwt, new_jti, new_exp = create_refresh_token(
            user_id=user.id,
            session_id=user_session.id,
            settings=self.settings,
        )
        new_access_jwt, _, _ = create_access_token(
            user_id=user.id,
            session_id=user_session.id,
            roles=roles,
            permissions=permissions,
            settings=self.settings,
        )
        user_session.refresh_jti = new_jti
        user_session.expires_at = new_exp
        user_session.last_seen_at = datetime.now(UTC)
        self.sessions.save(user_session)
        self.session.commit()

        return TokenPairResponse(
            access_token=new_access_jwt,
            refresh_token=new_refresh_jwt,
            expires_in_seconds=self.settings.access_token_expire_minutes * 60,
            session_id=user_session.id,
        )

    def verify_account(self, verification_token: str) -> User:
        """Verify a user account from a signed verification JWT."""
        claims = decode_token(
            verification_token,
            expected_type="verification",
            settings=self.settings,
        )
        user = self.users.get_or_404(claims.sub, resource_name="User")
        if not user.is_verified:
            user.is_verified = True
            user.verified_at = datetime.now(UTC)
            self.users.save(user)
            self.session.commit()
        return user

    def logout(self, session_id: str, user_id: str) -> None:
        """Revoke the current login session."""
        user_session = self.sessions.get_by_id(session_id)
        if (
            user_session is not None
            and user_session.user_id == user_id
            and not user_session.is_revoked
        ):
            self.sessions.revoke_session(user_session)
            AuditService(self.session, settings=self.settings).record_event(
                action="auth.logout",
                resource_type="user_session",
                resource_id=user_session.id,
                actor_user_id=user_id,
            )
            self.session.commit()

    def change_password(self, user: User, payload: ChangePasswordRequest) -> None:
        """Validate current password, rotate password hash, and revoke other sessions."""
        if not verify_password(payload.current_password, user.password_hash):
            raise AuthenticationError("Current password is incorrect.")
        if payload.current_password == payload.new_password:
            raise ValidationError("New password must differ from current password.")
        user.password_hash = hash_password(payload.new_password, rounds=self.settings.bcrypt_rounds)
        self.users.save(user)
        self.sessions.revoke_all_for_user(user.id)
        AuditService(self.session, settings=self.settings).record_event(
            action="auth.password_changed",
            resource_type="user",
            resource_id=user.id,
            actor_user_id=user.id,
        )
        self.session.commit()

    def assign_role(self, *, target_user_id: str, role_name: UserRole, actor_id: str) -> User:
        """Assign an RBAC role to an existing user."""
        self.seed_rbac()
        target = self.users.get_with_roles(target_user_id)
        if target is None:
            raise NotFoundError("Target user not found.")
        role = self.roles.get_by_name(role_name.value)
        if role is None:
            raise NotFoundError(f"Role '{role_name.value}' not found.")
        self.roles.assign_role_to_user(user=target, role=role, assigned_by=actor_id)
        AuditService(self.session, settings=self.settings).record_event(
            action="auth.role_assigned",
            resource_type="user",
            resource_id=target.id,
            actor_user_id=actor_id,
            details={"assigned_role": role_name.value},
        )
        self.session.commit()
        return self.users.get_with_roles(target_user_id) or target

    def to_user_response(self, user: User) -> AuthenticatedUserResponse:
        """Serialize a User ORM model with resolved roles and permissions."""
        loaded = self.users.get_with_roles(user.id) or user
        roles, permissions = self._get_user_roles_and_perms(loaded)
        return AuthenticatedUserResponse(
            id=loaded.id,
            email=loaded.email,
            username=loaded.username,
            full_name=loaded.full_name,
            phone=loaded.phone,
            is_active=loaded.is_active,
            is_verified=loaded.is_verified,
            roles=roles,
            permissions=permissions,
            last_login_at=loaded.last_login_at,
            created_at=loaded.created_at,
        )
