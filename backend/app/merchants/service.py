"""Merchant onboarding, profile management, and KYC verification workflow service."""

import json
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.audit.service import AuditService
from app.core.constants import MerchantStatus, UserRole
from app.core.exceptions import AuthorizationError, ConflictError, ValidationError
from app.core.identifiers import generate_reference
from app.core.masking import mask_account_reference
from app.models.users_merchants import Merchant, MerchantVerificationReview
from app.repositories.users_merchants import (
    MerchantRepository,
    MerchantVerificationReviewRepository,
)
from app.schemas.users_merchants import (
    MerchantRegisterRequest,
    MerchantResponse,
    MerchantUpdateRequest,
    MerchantVerificationDecisionRequest,
    MerchantVerificationSubmitRequest,
)
from app.services.base import BaseService


class MerchantService(BaseService):
    """Handles merchant lifecycle, ownership checks, and compliance verification."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self.merchants = MerchantRepository(session)
        self.reviews = MerchantVerificationReviewRepository(session)

    def _assert_owner_or_admin(
        self, merchant: Merchant, actor_id: str, actor_roles: frozenset[str]
    ) -> None:
        admin_roles = {UserRole.ADMIN.value, UserRole.SUPER_ADMIN.value}
        if merchant.owner_user_id != actor_id and not (actor_roles & admin_roles):
            raise AuthorizationError("You do not have permission to access this merchant.")

    def register_merchant(self, owner_user_id: str, payload: MerchantRegisterRequest) -> Merchant:
        """Register a new merchant business pending KYC verification."""
        if self.merchants.get_by_registration_number(payload.registration_number) is not None:
            raise ConflictError("A merchant with this registration number already exists.")

        merchant = Merchant(
            owner_user_id=owner_user_id,
            merchant_code=generate_reference("mrc"),
            business_name=payload.business_name.strip(),
            legal_name=payload.legal_name.strip(),
            registration_number=payload.registration_number.strip(),
            business_category=payload.business_category.strip().lower(),
            website_url=payload.website_url,
            support_email=payload.support_email.strip().lower(),
            country_code=payload.country_code,
            settlement_currency=payload.settlement_currency.value,
            status=MerchantStatus.PENDING_VERIFICATION.value,
            settlement_schedule=payload.settlement_schedule,
            simulated_payout_account=payload.simulated_payout_account,
        )
        self.merchants.create(merchant)
        self.session.commit()
        return merchant

    def get_merchant(
        self, merchant_id: str, *, actor_id: str, actor_roles: frozenset[str]
    ) -> Merchant:
        """Retrieve a merchant after enforcing ownership or admin/auditor/risk access."""
        merchant = self.merchants.get_or_404(merchant_id, resource_name="Merchant")
        privileged = {
            UserRole.ADMIN.value,
            UserRole.SUPER_ADMIN.value,
            UserRole.FINANCE_OPERATOR.value,
            UserRole.RISK_ANALYST.value,
            UserRole.AUDITOR.value,
        }
        if merchant.owner_user_id != actor_id and not (actor_roles & privileged):
            raise AuthorizationError("You are not authorized to view this merchant.")
        return merchant

    def update_merchant(
        self,
        merchant_id: str,
        payload: MerchantUpdateRequest,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
    ) -> Merchant:
        """Update mutable merchant contact and settlement configuration."""
        merchant = self.merchants.get_or_404(merchant_id, resource_name="Merchant")
        self._assert_owner_or_admin(merchant, actor_id, actor_roles)

        if payload.business_name is not None:
            merchant.business_name = payload.business_name.strip()
        if payload.website_url is not None:
            merchant.website_url = payload.website_url
        if payload.support_email is not None:
            merchant.support_email = payload.support_email.strip().lower()
        if payload.settlement_schedule is not None:
            merchant.settlement_schedule = payload.settlement_schedule
        if payload.simulated_payout_account is not None:
            merchant.simulated_payout_account = payload.simulated_payout_account

        self.merchants.save(merchant)
        self.session.commit()
        return merchant

    def submit_for_verification(
        self,
        merchant_id: str,
        payload: MerchantVerificationSubmitRequest,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
    ) -> tuple[Merchant, MerchantVerificationReview]:
        """Submit merchant KYC checklist for compliance review."""
        merchant = self.merchants.get_or_404(merchant_id, resource_name="Merchant")
        self._assert_owner_or_admin(merchant, actor_id, actor_roles)

        allowed = {MerchantStatus.PENDING_VERIFICATION.value, MerchantStatus.REJECTED.value}
        if merchant.status not in allowed:
            raise ConflictError(
                f"Cannot submit verification while merchant status is '{merchant.status}'."
            )
        if not payload.documents_confirmed or not payload.tax_id_confirmed:
            raise ValidationError(
                "Both business documents and tax identification must be confirmed "
                "before submission."
            )

        merchant.status = MerchantStatus.UNDER_REVIEW.value
        merchant.rejection_reason = None
        self.merchants.save(merchant)

        review = MerchantVerificationReview(
            merchant_id=merchant.id,
            submitted_by=actor_id,
            decision="submitted",
            notes=payload.notes,
            checklist_json=json.dumps(
                {
                    "documents_confirmed": payload.documents_confirmed,
                    "tax_id_confirmed": payload.tax_id_confirmed,
                }
            ),
        )
        self.reviews.create(review)
        AuditService(self.session).record_event(
            action="merchant.verification_submitted",
            resource_type="merchant",
            resource_id=merchant.id,
            actor_user_id=actor_id,
            details={"status": merchant.status},
        )
        self.session.commit()
        return merchant, review

    def review_verification(
        self,
        merchant_id: str,
        payload: MerchantVerificationDecisionRequest,
        *,
        reviewer_id: str,
    ) -> tuple[Merchant, MerchantVerificationReview]:
        """Apply a compliance decision (approve, reject, suspend, request_info) to a merchant."""
        merchant = self.merchants.get_or_404(merchant_id, resource_name="Merchant")
        now = datetime.now(UTC)

        if payload.decision == "approve":
            if merchant.status not in {
                MerchantStatus.UNDER_REVIEW.value,
                MerchantStatus.SUSPENDED.value,
            }:
                raise ConflictError(
                    f"Merchant must be under review or suspended to approve "
                    f"(got '{merchant.status}')."
                )
            merchant.status = MerchantStatus.VERIFIED.value
            merchant.verified_at = now
            merchant.verified_by = reviewer_id
            merchant.rejection_reason = None
            if payload.custom_fee_rate is not None:
                merchant.custom_fee_rate = payload.custom_fee_rate
            if payload.custom_fixed_fee is not None:
                merchant.custom_fixed_fee = payload.custom_fixed_fee
        elif payload.decision == "reject":
            if not payload.notes:
                raise ValidationError("Rejection notes are required when rejecting a merchant.")
            merchant.status = MerchantStatus.REJECTED.value
            merchant.rejection_reason = payload.notes
        elif payload.decision == "suspend":
            merchant.status = MerchantStatus.SUSPENDED.value
            merchant.rejection_reason = payload.notes
        elif payload.decision == "request_info":
            merchant.status = MerchantStatus.PENDING_VERIFICATION.value
            merchant.rejection_reason = payload.notes

        self.merchants.save(merchant)
        review = MerchantVerificationReview(
            merchant_id=merchant.id,
            submitted_by=merchant.owner_user_id,
            reviewer_id=reviewer_id,
            decision=payload.decision,
            notes=payload.notes,
            reviewed_at=now,
        )
        self.reviews.create(review)
        AuditService(self.session).record_event(
            action="merchant.verification_reviewed",
            resource_type="merchant",
            resource_id=merchant.id,
            actor_user_id=reviewer_id,
            details={"decision": payload.decision, "status": merchant.status},
        )
        self.session.commit()
        return merchant, review

    def to_merchant_response(self, merchant: Merchant) -> MerchantResponse:
        """Convert Merchant ORM model to masked API response."""
        masked_acct = (
            mask_account_reference(merchant.simulated_payout_account)
            if merchant.simulated_payout_account
            else None
        )
        return MerchantResponse(
            id=merchant.id,
            owner_user_id=merchant.owner_user_id,
            merchant_code=merchant.merchant_code,
            business_name=merchant.business_name,
            legal_name=merchant.legal_name,
            registration_number=merchant.registration_number,
            business_category=merchant.business_category,
            website_url=merchant.website_url,
            support_email=merchant.support_email,
            country_code=merchant.country_code,
            settlement_currency=merchant.settlement_currency,
            status=merchant.status,
            custom_fee_rate=merchant.custom_fee_rate,
            custom_fixed_fee=merchant.custom_fixed_fee,
            settlement_schedule=merchant.settlement_schedule,
            simulated_payout_account_masked=masked_acct,
            verified_at=merchant.verified_at,
            rejection_reason=merchant.rejection_reason,
            created_at=merchant.created_at,
        )
