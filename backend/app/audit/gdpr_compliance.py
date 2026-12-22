"""GDPR Data Subject Access Request (DSAR) exporter and statutory-safe PII anonymizer."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError
from app.core.identifiers import generate_reference, hash_request_payload
from app.core.masking import mask_email
from app.models.auth import User, UserSession
from app.models.payments_wallets import Payment, Wallet
from app.models.users_merchants import Customer


@dataclass(frozen=True, slots=True)
class DSARExportPackage:
    """Structured Data Subject Access Request portable JSON bundle."""

    request_reference: str
    user_id: str
    generated_at: datetime
    profile: dict[str, Any]
    customer_billing: dict[str, Any] | None
    wallets_count: int
    payments_count: int
    active_sessions_count: int
    checksum_sha256: str


@dataclass(frozen=True, slots=True)
class ErasureOutcome:
    """Audit outcome after pseudonymizing PII while keeping financial ledger records."""

    request_reference: str
    user_id: str
    anonymized_email: str
    revoked_sessions: int
    preserved_financial_payment_rows: int
    completed_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class GDPRComplianceManager:
    """Manages GDPR Article 15 data portability exports and Article 17 erasure."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def export_subject_data(
        self,
        user_id: str,
        *,
        now: datetime | None = None,
    ) -> DSARExportPackage:
        """Assemble portable JSON DSAR package across user, customer, wallets, and payments."""
        user = self.session.execute(
            select(User).where(User.id == user_id)
        ).scalar_one_or_none()
        if user is None:
            raise NotFoundError("User not found for DSAR export.", details={"user_id": user_id})

        cust = self.session.execute(
            select(Customer).where(Customer.user_id == user_id)
        ).scalar_one_or_none()
        wallets = list(
            self.session.execute(select(Wallet).where(Wallet.owner_user_id == user_id))
            .scalars()
            .all()
        )
        payments = list(
            self.session.execute(
                select(Payment).where(Payment.customer_user_id == user_id)
            )
            .scalars()
            .all()
        )
        sessions = list(
            self.session.execute(
                select(UserSession).where(
                    UserSession.user_id == user_id, UserSession.is_revoked.is_(False)
                )
            )
            .scalars()
            .all()
        )

        profile = {
            "id": user.id,
            "username": user.username,
            "email_masked": mask_email(user.email),
            "full_name": user.full_name,
            "is_active": user.is_active,
            "is_verified": user.is_verified,
            "created_at": user.created_at.isoformat(),
        }
        billing = (
            {
                "customer_code": cust.customer_code,
                "country_code": cust.country_code,
                "default_currency": cust.default_currency,
                "kyc_tier": cust.kyc_tier,
                "billing_city": cust.billing_city,
            }
            if cust is not None
            else None
        )
        digest = hash_request_payload(
            {
                "profile": profile,
                "billing": billing,
                "wallet_refs": [w.wallet_reference for w in wallets],
                "payment_refs": [p.payment_reference for p in payments],
            }
        )
        return DSARExportPackage(
            request_reference=generate_reference("dsar"),
            user_id=user.id,
            generated_at=now or datetime.now(UTC),
            profile=profile,
            customer_billing=billing,
            wallets_count=len(wallets),
            payments_count=len(payments),
            active_sessions_count=len(sessions),
            checksum_sha256=digest,
        )

    def execute_right_to_erasure(
        self,
        user_id: str,
        *,
        now: datetime | None = None,
    ) -> ErasureOutcome:
        """Anonymize direct PII, revoke tokens/sessions, and retain statutory ledger rows."""
        user = self.session.execute(
            select(User).where(User.id == user_id)
        ).scalar_one_or_none()
        if user is None:
            raise NotFoundError("User not found for erasure.", details={"user_id": user_id})
        if user.is_deleted and user.email.endswith("@erased.payflow.invalid"):
            raise ConflictError("User PII has already been anonymized under GDPR erasure.")

        ts = now or datetime.now(UTC)
        anon_tag = generate_reference("anon")
        anon_email = f"{anon_tag}@erased.payflow.invalid"

        user.email = anon_email
        user.username = anon_tag
        user.full_name = "Erased PayFlow User"
        user.phone = None
        user.is_active = False
        user.is_deleted = True
        user.deleted_at = ts

        cust = self.session.execute(
            select(Customer).where(Customer.user_id == user_id)
        ).scalar_one_or_none()
        if cust is not None:
            cust.billing_address_line1 = None
            cust.billing_city = None
            cust.billing_postal_code = None

        revoked_count = 0
        sessions = list(
            self.session.execute(
                select(UserSession).where(
                    UserSession.user_id == user_id, UserSession.is_revoked.is_(False)
                )
            )
            .scalars()
            .all()
        )
        for sess in sessions:
            sess.is_revoked = True
            sess.revoked_at = ts
            revoked_count += 1

        pay_count = len(
            list(
                self.session.execute(
                    select(Payment.id).where(Payment.customer_user_id == user_id)
                )
                .scalars()
                .all()
            )
        )
        self.session.flush()
        return ErasureOutcome(
            request_reference=generate_reference("ers"),
            user_id=user.id,
            anonymized_email=anon_email,
            revoked_sessions=revoked_count,
            preserved_financial_payment_rows=pay_count,
            completed_at=ts,
        )
