"""Repositories for users, RBAC roles/permissions, and login sessions."""

from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.models.auth import (
    Permission,
    Role,
    RolePermission,
    User,
    UserRoleAssignment,
    UserSession,
)
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    """Data access operations for User accounts."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, User)

    def get_by_email(self, email: str) -> User | None:
        """Fetch an active (non-deleted) user by normalized email."""
        stmt = self._base_query().where(User.email == email.strip().lower())
        return self.session.execute(stmt).scalar_one_or_none()

    def get_by_username(self, username: str) -> User | None:
        """Fetch a user by normalized username."""
        stmt = self._base_query().where(User.username == username.strip().lower())
        return self.session.execute(stmt).scalar_one_or_none()

    def get_by_identifier(self, email_or_username: str) -> User | None:
        """Fetch a user matching either email or username (case-insensitive)."""
        normalized = email_or_username.strip().lower()
        stmt = (
            self._base_query()
            .options(joinedload(User.role_assignments).joinedload(UserRoleAssignment.role))
            .where(or_(User.email == normalized, User.username == normalized))
        )
        return self.session.execute(stmt).unique().scalar_one_or_none()

    def get_with_roles(self, user_id: str) -> User | None:
        """Fetch a user with eager-loaded role assignments."""
        stmt = (
            self._base_query()
            .options(joinedload(User.role_assignments).joinedload(UserRoleAssignment.role))
            .where(User.id == user_id)
        )
        return self.session.execute(stmt).unique().scalar_one_or_none()


class RoleRepository(BaseRepository[Role]):
    """Data access and seeding operations for RBAC roles and permissions."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, Role)

    def get_by_name(self, name: str) -> Role | None:
        """Fetch a role by canonical name."""
        stmt = select(Role).where(Role.name == name)
        return self.session.execute(stmt).scalar_one_or_none()

    def get_permission_by_code(self, code: str) -> Permission | None:
        """Fetch a permission by code."""
        stmt = select(Permission).where(Permission.code == code)
        return self.session.execute(stmt).scalar_one_or_none()

    def ensure_role_permission(self, role: Role, permission: Permission) -> None:
        """Idempotently bind a permission to a role."""
        stmt = select(RolePermission).where(
            RolePermission.role_id == role.id,
            RolePermission.permission_id == permission.id,
        )
        if self.session.execute(stmt).scalar_one_or_none() is None:
            self.session.add(RolePermission(role_id=role.id, permission_id=permission.id))

    def assign_role_to_user(
        self,
        *,
        user: User,
        role: Role,
        assigned_by: str | None = None,
    ) -> UserRoleAssignment:
        """Idempotently assign a role to a user."""
        stmt = select(UserRoleAssignment).where(
            UserRoleAssignment.user_id == user.id,
            UserRoleAssignment.role_id == role.id,
        )
        existing = self.session.execute(stmt).scalar_one_or_none()
        if existing is not None:
            return existing
        assignment = UserRoleAssignment(user_id=user.id, role_id=role.id, assigned_by=assigned_by)
        self.session.add(assignment)
        self.session.flush()
        return assignment


class UserSessionRepository(BaseRepository[UserSession]):
    """Data access operations for login session tracking and revocation."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, UserSession)

    def get_active_by_id(self, session_id: str) -> UserSession | None:
        """Fetch an unrevoked, unexpired session."""
        now = datetime.now(UTC)
        stmt = select(UserSession).where(
            UserSession.id == session_id,
            UserSession.is_revoked.is_(False),
            UserSession.expires_at > now,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def list_for_user(self, user_id: str) -> list[UserSession]:
        """List all sessions for a user ordered newest first."""
        stmt = (
            select(UserSession)
            .where(UserSession.user_id == user_id)
            .order_by(UserSession.created_at.desc())
        )
        return list(self.session.execute(stmt).scalars().all())

    def revoke_session(self, user_session: UserSession) -> UserSession:
        """Mark a single session as revoked."""
        user_session.is_revoked = True
        user_session.revoked_at = datetime.now(UTC)
        return self.save(user_session)

    def revoke_all_for_user(self, user_id: str) -> int:
        """Revoke all active sessions belonging to a user."""
        now = datetime.now(UTC)
        stmt = select(UserSession).where(
            UserSession.user_id == user_id,
            UserSession.is_revoked.is_(False),
        )
        sessions = list(self.session.execute(stmt).scalars().all())
        for item in sessions:
            item.is_revoked = True
            item.revoked_at = now
        self.session.flush()
        return len(sessions)
