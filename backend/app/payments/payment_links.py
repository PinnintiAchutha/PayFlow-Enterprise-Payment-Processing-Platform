"""Hosted Payment Links, reusable checkout sessions, QR invoice tokens, and expiry rules."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ConflictError, LimitExceededError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount


class PaymentLinkStatus(StrEnum):
    """Lifecycle states of a shareable hosted payment link."""

    ACTIVE = "active"
    COMPLETED = "completed"
    EXPIRED = "expired"
    DEACTIVATED = "deactivated"


@dataclass
class PaymentLink:
    """Shareable merchant checkout URL configuration tracking redemption limits."""

    link_reference: str
    merchant_id: str
    created_by_user_id: str
    title: str
    description: str
    amount: Decimal
    currency: Currency
    allow_custom_tip: bool
    max_redemptions: int
    redemption_count: int
    status: PaymentLinkStatus
    expires_at: datetime
    checkout_url: str
    qr_payload_uri: str
    redeemed_payment_refs: list[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, slots=True)
class LinkRedemptionReceipt:
    """Result of redeeming an active PaymentLink into a checkout amount."""

    link_reference: str
    payment_reference: str
    base_amount: Decimal
    tip_amount: Decimal
    total_charged: Decimal
    currency: Currency
    remaining_redemptions: int
    redeemed_at: datetime


class PaymentLinkManager:
    """Manages hosted payment link generation, validation, redemption, and deactivation."""

    DEFAULT_BASE_URL = "https://checkout.payflow.example.com/pay"

    def __init__(self, *, base_url: str = DEFAULT_BASE_URL) -> None:
        self.base_url = base_url.rstrip("/")
        self._links: dict[str, PaymentLink] = {}

    def create_link(
        self,
        *,
        merchant_id: str,
        created_by_user_id: str,
        title: str,
        amount: Decimal,
        currency: Currency = Currency.USD,
        description: str = "",
        allow_custom_tip: bool = False,
        max_redemptions: int = 1,
        ttl_hours: int = 72,
        now: datetime | None = None,
    ) -> PaymentLink:
        """Create a validated single-use or multi-use hosted payment link."""
        if len(title.strip()) < 2:
            raise ValidationError("Payment link title must be at least 2 characters.")
        if max_redemptions < 1 or max_redemptions > 10_000:
            raise ValidationError("max_redemptions must be between 1 and 10000.")
        if ttl_hours < 1 or ttl_hours > 8760:
            raise ValidationError("ttl_hours must be between 1 and 8760.")

        q_amt = validate_positive_amount(amount, currency)
        ts = now or datetime.now(UTC)
        ref = generate_reference("plink")
        url = f"{self.base_url}/{ref}"
        qr_uri = f"payflow://pay?ref={ref}&amt={format(q_amt, 'f')}&ccy={currency.value}"

        link = PaymentLink(
            link_reference=ref,
            merchant_id=merchant_id,
            created_by_user_id=created_by_user_id,
            title=title.strip(),
            description=description.strip(),
            amount=q_amt,
            currency=currency,
            allow_custom_tip=allow_custom_tip,
            max_redemptions=max_redemptions,
            redemption_count=0,
            status=PaymentLinkStatus.ACTIVE,
            expires_at=ts + timedelta(hours=ttl_hours),
            checkout_url=url,
            qr_payload_uri=qr_uri,
            created_at=ts,
            updated_at=ts,
        )
        self._links[ref] = link
        return link

    def get_link(self, link_reference: str) -> PaymentLink:
        """Retrieve a PaymentLink or raise NotFoundError."""
        link = self._links.get(link_reference)
        if link is None:
            raise NotFoundError(
                "PaymentLink not found.",
                details={"link_reference": link_reference},
            )
        return link

    def list_links(
        self,
        *,
        merchant_id: str | None = None,
        status: PaymentLinkStatus | None = None,
    ) -> list[PaymentLink]:
        """List hosted payment links optionally filtered by merchant and lifecycle status."""
        items = list(self._links.values())
        if merchant_id is not None:
            items = [link for link in items if link.merchant_id == merchant_id]
        if status is not None:
            items = [link for link in items if link.status == status]
        return sorted(items, key=lambda link: link.created_at, reverse=True)

    def redeem_link(
        self,
        link_reference: str,
        *,
        payment_reference: str | None = None,
        tip_amount: Decimal = Decimal("0.00"),
        now: datetime | None = None,
    ) -> LinkRedemptionReceipt:
        """Consume one redemption slot enforcing expiry, active state, and tip bounds."""
        link = self.get_link(link_reference)
        ts = now or datetime.now(UTC)

        if link.status == PaymentLinkStatus.DEACTIVATED:
            raise ConflictError("Payment link has been deactivated by merchant.")
        if link.status == PaymentLinkStatus.COMPLETED:
            raise ConflictError("Payment link redemption limit has already been exhausted.")
        if link.status == PaymentLinkStatus.EXPIRED or ts > link.expires_at:
            link.status = PaymentLinkStatus.EXPIRED
            link.updated_at = ts
            raise ConflictError("Payment link has expired.")

        q_tip = quantize_amount(tip_amount, link.currency)
        if q_tip < Decimal("0"):
            raise ValidationError("Tip amount cannot be negative.")
        if q_tip > Decimal("0") and not link.allow_custom_tip:
            raise ValidationError("This payment link does not accept custom tips.")
        if q_tip > link.amount:
            raise LimitExceededError("Tip amount cannot exceed base invoice amount.")

        pay_ref = payment_reference or generate_reference("pay")
        total = quantize_amount(link.amount + q_tip, link.currency)
        link.redemption_count += 1
        link.redeemed_payment_refs.append(pay_ref)
        link.updated_at = ts

        if link.redemption_count >= link.max_redemptions:
            link.status = PaymentLinkStatus.COMPLETED

        remaining = max(0, link.max_redemptions - link.redemption_count)
        return LinkRedemptionReceipt(
            link_reference=link.link_reference,
            payment_reference=pay_ref,
            base_amount=link.amount,
            tip_amount=q_tip,
            total_charged=total,
            currency=link.currency,
            remaining_redemptions=remaining,
            redeemed_at=ts,
        )

    def deactivate_link(
        self,
        link_reference: str,
        *,
        now: datetime | None = None,
    ) -> PaymentLink:
        """Deactivate an active payment link so no further redemptions succeed."""
        link = self.get_link(link_reference)
        if link.status in {PaymentLinkStatus.COMPLETED, PaymentLinkStatus.EXPIRED}:
            raise ConflictError(
                f"Cannot deactivate payment link in status '{link.status.value}'."
            )
        link.status = PaymentLinkStatus.DEACTIVATED
        link.updated_at = now or datetime.now(UTC)
        return link
