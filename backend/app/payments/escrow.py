"""Multi-party marketplace split payments, escrow holds, releases, and clawbacks."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ConflictError, LimitExceededError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import allocate_proportionally, quantize_amount, validate_positive_amount


class EscrowStatus(StrEnum):
    """Lifecycle states of a multi-party escrow hold order."""

    HELD = "held"
    PARTIALLY_RELEASED = "partially_released"
    FROZEN_DISPUTE = "frozen_dispute"
    RELEASED = "released"
    CLAWED_BACK = "clawed_back"


@dataclass(frozen=True, slots=True)
class SplitRuleInput:
    """Percentage weight or fixed share assigned to a marketplace recipient."""

    recipient_merchant_id: str
    role: str  # seller, platform_fee, referrer, shipping_partner
    weight_bps: int  # 10000 bps = 100.00%


@dataclass
class EscrowAllocation:
    """Mutable per-recipient escrow entitlement tracking holds, releases, and clawbacks."""

    allocation_reference: str
    recipient_merchant_id: str
    role: str
    weight_bps: int
    initial_amount: Decimal
    released_amount: Decimal
    clawed_back_amount: Decimal

    @property
    def remaining_held(self) -> Decimal:
        """Return unreleased, un-clawed funds still held in escrow."""
        return self.initial_amount - self.released_amount - self.clawed_back_amount


@dataclass(frozen=True, slots=True)
class EscrowMovement:
    """Immutable movement log line for an escrow order."""

    movement_reference: str
    movement_type: str  # hold, release, freeze, unfreeze, clawback
    amount: Decimal
    currency: Currency
    recipient_merchant_id: str | None
    notes: str
    created_at: datetime


@dataclass
class MarketplaceEscrowOrder:
    """Multi-party payment split held in escrow until fulfillment or refund clawback."""

    escrow_reference: str
    payment_reference: str
    currency: Currency
    gross_amount: Decimal
    status: EscrowStatus
    allocations: list[EscrowAllocation]
    movements: list[EscrowMovement] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def total_held(self) -> Decimal:
        """Sum of currently unreleased held funds across all allocations."""
        return sum((a.remaining_held for a in self.allocations), start=Decimal("0"))

    @property
    def total_released(self) -> Decimal:
        """Sum of funds released to recipients."""
        return sum((a.released_amount for a in self.allocations), start=Decimal("0"))

    @property
    def total_clawed_back(self) -> Decimal:
        """Sum of funds clawed back due to refunds or disputes."""
        return sum((a.clawed_back_amount for a in self.allocations), start=Decimal("0"))


@dataclass(frozen=True, slots=True)
class RecipientEscrowSummary:
    """Aggregated escrow position for an individual marketplace participant."""

    recipient_merchant_id: str
    currency: Currency
    active_orders: int
    total_held_amount: Decimal
    total_released_amount: Decimal
    total_clawed_back_amount: Decimal


class MarketplaceEscrowEngine:
    """Manages multi-vendor split allocation, milestone releases, freezes, and clawbacks."""

    def __init__(self) -> None:
        self._orders: dict[str, MarketplaceEscrowOrder] = {}
        self._by_payment: dict[str, str] = {}

    def create_split_escrow(
        self,
        *,
        payment_reference: str,
        gross_amount: Decimal,
        currency: Currency,
        splits: list[SplitRuleInput],
        now: datetime | None = None,
    ) -> MarketplaceEscrowOrder:
        """Validate basis-point weights summing to 10,000 bps and create held allocations."""
        if payment_reference in self._by_payment:
            raise ConflictError(
                f"Escrow order already exists for payment '{payment_reference}'.",
                details={"payment_reference": payment_reference},
            )
        if not splits:
            raise ValidationError("At least one split rule is required.")

        total_bps = sum(s.weight_bps for s in splits)
        if total_bps != 10_000:
            raise ValidationError(
                "Marketplace split weights must sum strictly to 10000 bps (100.00%).",
                details={"total_bps": total_bps},
            )
        if any(s.weight_bps <= 0 for s in splits):
            raise ValidationError("All split rules must have positive weight_bps.")

        seen_pairs: set[tuple[str, str]] = set()
        for s in splits:
            key = (s.recipient_merchant_id, s.role)
            if key in seen_pairs:
                raise ValidationError(
                    f"Duplicate split rule for merchant '{s.recipient_merchant_id}' "
                    f"role '{s.role}'."
                )
            seen_pairs.add(key)

        q_gross = validate_positive_amount(gross_amount, currency)
        shares = allocate_proportionally(
            q_gross,
            [Decimal(s.weight_bps) for s in splits],
            currency=currency,
        )

        ts = now or datetime.now(UTC)
        escrow_ref = generate_reference("esc")
        allocations = [
            EscrowAllocation(
                allocation_reference=generate_reference("alc"),
                recipient_merchant_id=rule.recipient_merchant_id,
                role=rule.role,
                weight_bps=rule.weight_bps,
                initial_amount=share,
                released_amount=quantize_amount(Decimal("0"), currency),
                clawed_back_amount=quantize_amount(Decimal("0"), currency),
            )
            for rule, share in zip(splits, shares, strict=True)
        ]

        order = MarketplaceEscrowOrder(
            escrow_reference=escrow_ref,
            payment_reference=payment_reference,
            currency=currency,
            gross_amount=q_gross,
            status=EscrowStatus.HELD,
            allocations=allocations,
            movements=[
                EscrowMovement(
                    movement_reference=generate_reference("emv"),
                    movement_type="hold",
                    amount=q_gross,
                    currency=currency,
                    recipient_merchant_id=None,
                    notes=f"Initial escrow hold split across {len(allocations)} recipients.",
                    created_at=ts,
                )
            ],
            created_at=ts,
            updated_at=ts,
        )
        self._orders[escrow_ref] = order
        self._by_payment[payment_reference] = escrow_ref
        return order

    def get_order(self, escrow_reference: str) -> MarketplaceEscrowOrder:
        """Retrieve an escrow order by reference or raise NotFoundError."""
        order = self._orders.get(escrow_reference)
        if order is None:
            raise NotFoundError(
                "MarketplaceEscrowOrder not found.",
                details={"escrow_reference": escrow_reference},
            )
        return order

    def list_orders(self, *, merchant_id: str | None = None) -> list[MarketplaceEscrowOrder]:
        """List all escrow orders optionally filtered to orders involving a merchant."""
        orders = list(self._orders.values())
        if merchant_id is not None:
            orders = [
                o
                for o in orders
                if any(a.recipient_merchant_id == merchant_id for a in o.allocations)
            ]
        return sorted(orders, key=lambda o: o.created_at, reverse=True)

    def freeze_for_dispute(
        self,
        escrow_reference: str,
        *,
        reason: str,
        now: datetime | None = None,
    ) -> MarketplaceEscrowOrder:
        """Freeze held escrow disbursements during an active chargeback dispute."""
        order = self.get_order(escrow_reference)
        if order.status in {EscrowStatus.RELEASED, EscrowStatus.CLAWED_BACK}:
            raise ConflictError(
                f"Cannot freeze escrow order in terminal status '{order.status.value}'."
            )
        ts = now or datetime.now(UTC)
        order.status = EscrowStatus.FROZEN_DISPUTE
        order.updated_at = ts
        order.movements.append(
            EscrowMovement(
                movement_reference=generate_reference("emv"),
                movement_type="freeze",
                amount=quantize_amount(order.total_held, order.currency),
                currency=order.currency,
                recipient_merchant_id=None,
                notes=reason.strip() or "Frozen pending dispute investigation.",
                created_at=ts,
            )
        )
        return order

    def unfreeze_escrow(
        self,
        escrow_reference: str,
        *,
        notes: str = "Dispute cleared; escrow resumed.",
        now: datetime | None = None,
    ) -> MarketplaceEscrowOrder:
        """Restore a dispute-frozen escrow back to held or partially released status."""
        order = self.get_order(escrow_reference)
        if order.status != EscrowStatus.FROZEN_DISPUTE:
            raise ConflictError("Only frozen escrow orders can be unfrozen.")
        ts = now or datetime.now(UTC)
        order.status = (
            EscrowStatus.PARTIALLY_RELEASED
            if order.total_released > Decimal("0")
            else EscrowStatus.HELD
        )
        order.updated_at = ts
        order.movements.append(
            EscrowMovement(
                movement_reference=generate_reference("emv"),
                movement_type="unfreeze",
                amount=quantize_amount(order.total_held, order.currency),
                currency=order.currency,
                recipient_merchant_id=None,
                notes=notes.strip(),
                created_at=ts,
            )
        )
        return order

    def release_funds(
        self,
        escrow_reference: str,
        *,
        amount: Decimal | None = None,
        notes: str = "Milestone disbursement released.",
        now: datetime | None = None,
    ) -> MarketplaceEscrowOrder:
        """Release all or partial remaining held escrow proportionally across recipients."""
        order = self.get_order(escrow_reference)
        if order.status == EscrowStatus.FROZEN_DISPUTE:
            raise ConflictError("Cannot release funds while escrow is frozen for dispute.")
        if order.status in {EscrowStatus.RELEASED, EscrowStatus.CLAWED_BACK}:
            raise ConflictError(
                f"Cannot release funds when escrow is '{order.status.value}'."
            )

        held_total = quantize_amount(order.total_held, order.currency)
        if held_total <= Decimal("0"):
            raise ConflictError("No remaining held funds to release.")

        target_release = (
            held_total
            if amount is None
            else validate_positive_amount(amount, order.currency)
        )
        if target_release > held_total:
            raise LimitExceededError(
                "Requested release exceeds remaining held escrow balance.",
                details={
                    "remaining_held": str(held_total),
                    "requested": str(target_release),
                },
            )

        weights = [max(Decimal("0"), a.remaining_held) for a in order.allocations]
        release_parts = allocate_proportionally(target_release, weights, currency=order.currency)
        ts = now or datetime.now(UTC)

        for alloc, part in zip(order.allocations, release_parts, strict=True):
            if part > Decimal("0"):
                alloc.released_amount = quantize_amount(
                    alloc.released_amount + part, order.currency
                )
                order.movements.append(
                    EscrowMovement(
                        movement_reference=generate_reference("emv"),
                        movement_type="release",
                        amount=part,
                        currency=order.currency,
                        recipient_merchant_id=alloc.recipient_merchant_id,
                        notes=notes.strip(),
                        created_at=ts,
                    )
                )

        remaining_after = quantize_amount(order.total_held, order.currency)
        order.status = (
            EscrowStatus.RELEASED
            if remaining_after == Decimal("0")
            else EscrowStatus.PARTIALLY_RELEASED
        )
        order.updated_at = ts
        return order

    def clawback_for_refund(
        self,
        escrow_reference: str,
        *,
        refund_amount: Decimal,
        reason: str = "Proportional escrow clawback for refund.",
        now: datetime | None = None,
    ) -> MarketplaceEscrowOrder:
        """Reclaim unreleased escrow funds proportionally when a split payment is refunded."""
        order = self.get_order(escrow_reference)
        held_total = quantize_amount(order.total_held, order.currency)
        req_clawback = validate_positive_amount(refund_amount, order.currency)
        if req_clawback > held_total:
            raise LimitExceededError(
                "Clawback amount exceeds remaining held escrow balance.",
                details={
                    "remaining_held": str(held_total),
                    "requested": str(req_clawback),
                },
            )

        weights = [max(Decimal("0"), a.remaining_held) for a in order.allocations]
        parts = allocate_proportionally(req_clawback, weights, currency=order.currency)
        ts = now or datetime.now(UTC)

        for alloc, part in zip(order.allocations, parts, strict=True):
            if part > Decimal("0"):
                alloc.clawed_back_amount = quantize_amount(
                    alloc.clawed_back_amount + part, order.currency
                )
                order.movements.append(
                    EscrowMovement(
                        movement_reference=generate_reference("emv"),
                        movement_type="clawback",
                        amount=part,
                        currency=order.currency,
                        recipient_merchant_id=alloc.recipient_merchant_id,
                        notes=reason.strip(),
                        created_at=ts,
                    )
                )

        remaining_after = quantize_amount(order.total_held, order.currency)
        if remaining_after == Decimal("0") and order.total_released == Decimal("0"):
            order.status = EscrowStatus.CLAWED_BACK
        elif remaining_after == Decimal("0"):
            order.status = EscrowStatus.RELEASED
        order.updated_at = ts
        return order

    def get_recipient_summary(
        self,
        *,
        recipient_merchant_id: str,
        currency: Currency = Currency.USD,
    ) -> RecipientEscrowSummary:
        """Aggregate escrow balances across all marketplace split orders for a recipient."""
        held = Decimal("0")
        released = Decimal("0")
        clawed = Decimal("0")
        active = 0
        for order in self._orders.values():
            if order.currency != currency:
                continue
            for alloc in order.allocations:
                if alloc.recipient_merchant_id == recipient_merchant_id:
                    active += 1
                    held += alloc.remaining_held
                    released += alloc.released_amount
                    clawed += alloc.clawed_back_amount

        return RecipientEscrowSummary(
            recipient_merchant_id=recipient_merchant_id,
            currency=currency,
            active_orders=active,
            total_held_amount=quantize_amount(held, currency),
            total_released_amount=quantize_amount(released, currency),
            total_clawed_back_amount=quantize_amount(clawed, currency),
        )
