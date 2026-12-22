"""User profile, customer onboarding, and administrative user management service."""

from decimal import Decimal

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.constants import Currency
from app.core.exceptions import ConflictError
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.users_merchants import Customer
from app.repositories.auth import UserRepository, UserSessionRepository
from app.repositories.users_merchants import CustomerRepository
from app.schemas.users_merchants import (
    CustomerProfileUpdateRequest,
    UserProfileUpdateRequest,
)
from app.services.base import BaseService

KYC_TIER_DAILY_LIMITS: dict[str, Decimal] = {
    "basic": Decimal("5000.0000"),
    "standard": Decimal("25000.0000"),
    "enhanced": Decimal("100000.0000"),
}


class UserProfileService(BaseService):
    """Coordinates user profile updates, customer profiles, and admin user controls."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self.users = UserRepository(session)
        self.sessions = UserSessionRepository(session)
        self.customers = CustomerRepository(session)

    def update_own_profile(self, user: User, payload: UserProfileUpdateRequest) -> User:
        """Update authenticated user's full name and phone number."""
        if payload.full_name is not None:
            user.full_name = payload.full_name.strip()
        if payload.phone is not None:
            user.phone = payload.phone.strip() or None
        self.users.save(user)
        self.session.commit()
        return self.users.get_with_roles(user.id) or user

    def get_or_create_customer_profile(self, user: User) -> Customer:
        """Return existing Customer record or auto-provision a default profile."""
        existing = self.customers.get_by_user_id(user.id)
        if existing is not None:
            return existing
        customer = Customer(
            user_id=user.id,
            customer_code=generate_reference("cus"),
            kyc_tier="basic",
            country_code="US",
            default_currency=Currency.USD.value,
            daily_spend_limit=KYC_TIER_DAILY_LIMITS["basic"],
        )
        self.customers.create(customer)
        self.session.commit()
        return customer

    def update_customer_profile(
        self, user: User, payload: CustomerProfileUpdateRequest
    ) -> Customer:
        """Update customer billing and currency preferences."""
        customer = self.get_or_create_customer_profile(user)
        if payload.country_code is not None:
            customer.country_code = payload.country_code
        if payload.default_currency is not None:
            customer.default_currency = payload.default_currency.value
        if payload.billing_address_line1 is not None:
            customer.billing_address_line1 = payload.billing_address_line1
        if payload.billing_city is not None:
            customer.billing_city = payload.billing_city
        if payload.billing_postal_code is not None:
            customer.billing_postal_code = payload.billing_postal_code
        self.customers.save(customer)
        self.session.commit()
        return customer

    def list_users(
        self,
        *,
        search: str | None = None,
        is_active: bool | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[User], int]:
        """Paginated user search for administrative oversight."""
        filters = []
        if is_active is not None:
            filters.append(User.is_active.is_(is_active))
        if search:
            term = f"%{search.strip()}%"
            filters.append(
                or_(
                    User.email.ilike(term),
                    User.username.ilike(term),
                    User.full_name.ilike(term),
                )
            )
        return self.users.list_paginated(offset=offset, limit=limit, filters=filters)

    def set_user_active_status(
        self, *, target_user_id: str, is_active: bool, actor_id: str
    ) -> User:
        """Activate or deactivate a user account; deactivation revokes active sessions."""
        if target_user_id == actor_id and not is_active:
            raise ConflictError("Administrators cannot deactivate their own active account.")
        target = self.users.get_or_404(target_user_id, resource_name="User")
        target.is_active = is_active
        self.users.save(target)
        if not is_active:
            self.sessions.revoke_all_for_user(target.id)
        self.session.commit()
        return self.users.get_with_roles(target.id) or target
