"""Repositories for Customer, Merchant, KYC Review, and APIClient models."""

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.users_merchants import (
    APIClient,
    Customer,
    Merchant,
    MerchantVerificationReview,
)
from app.repositories.base import BaseRepository


class CustomerRepository(BaseRepository[Customer]):
    """Data access for customer profiles."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, Customer)

    def get_by_user_id(self, user_id: str) -> Customer | None:
        """Fetch customer profile by linked user ID."""
        stmt = self._base_query().where(Customer.user_id == user_id)
        return self.session.execute(stmt).scalar_one_or_none()

    def get_by_code(self, customer_code: str) -> Customer | None:
        """Fetch customer profile by public customer code."""
        stmt = self._base_query().where(Customer.customer_code == customer_code)
        return self.session.execute(stmt).scalar_one_or_none()


class MerchantRepository(BaseRepository[Merchant]):
    """Data access and search for merchant profiles."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, Merchant)

    def get_by_code(self, merchant_code: str) -> Merchant | None:
        """Fetch merchant by unique merchant_code."""
        stmt = self._base_query().where(Merchant.merchant_code == merchant_code)
        return self.session.execute(stmt).scalar_one_or_none()

    def get_by_registration_number(self, registration_number: str) -> Merchant | None:
        """Fetch merchant by legal registration number."""
        stmt = self._base_query().where(
            Merchant.registration_number == registration_number.strip()
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def list_by_owner(self, owner_user_id: str) -> list[Merchant]:
        """List all merchants owned by a given user."""
        stmt = (
            self._base_query()
            .where(Merchant.owner_user_id == owner_user_id)
            .order_by(Merchant.created_at.desc())
        )
        return list(self.session.execute(stmt).scalars().all())

    def search_merchants(
        self,
        *,
        status: str | None = None,
        category: str | None = None,
        query: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[Merchant], int]:
        """Search and paginate merchants with optional status, category, and text filters."""
        filters = []
        if status:
            filters.append(Merchant.status == status)
        if category:
            filters.append(Merchant.business_category == category)
        if query:
            term = f"%{query.strip()}%"
            filters.append(
                or_(
                    Merchant.business_name.ilike(term),
                    Merchant.legal_name.ilike(term),
                    Merchant.merchant_code.ilike(term),
                )
            )
        return self.list_paginated(offset=offset, limit=limit, filters=filters)


class MerchantVerificationReviewRepository(BaseRepository[MerchantVerificationReview]):
    """Data access for merchant KYC review history."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, MerchantVerificationReview)

    def list_for_merchant(self, merchant_id: str) -> list[MerchantVerificationReview]:
        """Return verification history for a merchant ordered newest first."""
        stmt = (
            select(MerchantVerificationReview)
            .where(MerchantVerificationReview.merchant_id == merchant_id)
            .order_by(MerchantVerificationReview.created_at.desc())
        )
        return list(self.session.execute(stmt).scalars().all())


class APIClientRepository(BaseRepository[APIClient]):
    """Data access for programmatic API clients."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, APIClient)

    def get_active_by_hash(self, key_hash: str) -> APIClient | None:
        """Fetch an active, non-deleted API client matching a SHA-256 key hash."""
        stmt = self._base_query().where(
            APIClient.key_hash == key_hash,
            APIClient.is_active.is_(True),
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def list_for_owner(self, owner_user_id: str) -> list[APIClient]:
        """List API clients created by a user."""
        stmt = (
            self._base_query()
            .where(APIClient.owner_user_id == owner_user_id)
            .order_by(APIClient.created_at.desc())
        )
        return list(self.session.execute(stmt).scalars().all())
