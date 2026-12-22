"""Split-pay installment financing schedule builder, delinquency fee & refund rebalancer."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ConflictError, LimitExceededError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import allocate_proportionally, quantize_amount, validate_positive_amount


class InstallmentStatus(StrEnum):
    """Status of an individual scheduled split-pay installment slice."""

    SCHEDULED = "scheduled"
    PAID = "paid"
    PAST_DUE = "past_due"
    CANCELLED_REFUNDED = "cancelled_refunded"


@dataclass
class InstallmentSlice:
    """Single due-date tranche belonging to a Split-Pay installment plan."""

    installment_number: int
    due_date: date
    principal_due: Decimal
    paid_amount: Decimal
    late_fee: Decimal
    status: InstallmentStatus


@dataclass
class InstallmentPlan:
    """Customer installment agreement tracking principal, installments, and refunds."""

    plan_reference: str
    payment_reference: str
    customer_user_id: str
    merchant_id: str
    currency: Currency
    original_principal: Decimal
    refunded_principal: Decimal
    slices: list[InstallmentSlice] = field(default_factory=list)

    @property
    def remaining_balance(self) -> Decimal:
        """Sum unpaid principal and late fees across open installments."""
        return sum(
            (
                max(Decimal("0"), s.principal_due + s.late_fee - s.paid_amount)
                for s in self.slices
                if s.status != InstallmentStatus.CANCELLED_REFUNDED
            ),
            start=Decimal("0"),
        )


class InstallmentPlanEngine:
    """Builds exact minor-unit installment schedules, collects payments & handles refunds."""

    def __init__(self, *, cadence_days: int = 14) -> None:
        self.cadence_days = max(1, cadence_days)
        self._plans: dict[str, InstallmentPlan] = {}

    def create_plan(
        self,
        *,
        payment_reference: str,
        customer_user_id: str,
        merchant_id: str,
        total_amount: Decimal,
        currency: Currency,
        installments: int = 4,
        first_due_date: date | None = None,
    ) -> InstallmentPlan:
        """Partition ``total_amount`` evenly into ``installments`` with exact penny conservation."""
        if installments < 2 or installments > 24:
            raise ValidationError("Installment count must be between 2 and 24.")
        principal = validate_positive_amount(total_amount, currency)
        start = first_due_date or date.today()
        parts = allocate_proportionally(
            principal,
            [Decimal("1")] * installments,
            currency=currency,
        )
        zero = quantize_amount(Decimal("0"), currency)
        slices = [
            InstallmentSlice(
                installment_number=idx + 1,
                due_date=start + timedelta(days=idx * self.cadence_days),
                principal_due=part,
                paid_amount=zero,
                late_fee=zero,
                status=InstallmentStatus.SCHEDULED,
            )
            for idx, part in enumerate(parts)
        ]
        plan = InstallmentPlan(
            plan_reference=generate_reference("inst"),
            payment_reference=payment_reference,
            customer_user_id=customer_user_id,
            merchant_id=merchant_id,
            currency=currency,
            original_principal=principal,
            refunded_principal=zero,
            slices=slices,
        )
        self._plans[plan.plan_reference] = plan
        return plan

    def get_plan(self, plan_reference: str) -> InstallmentPlan:
        """Fetch installment plan by reference or raise NotFoundError."""
        plan = self._plans.get(plan_reference)
        if plan is None:
            raise NotFoundError(
                "InstallmentPlan not found.", details={"plan_reference": plan_reference}
            )
        return plan

    def pay_next_installment(self, plan_reference: str) -> InstallmentSlice:
        """Settle the earliest unpaid scheduled or past-due installment tranche."""
        plan = self.get_plan(plan_reference)
        for sl in plan.slices:
            if sl.status in {InstallmentStatus.SCHEDULED, InstallmentStatus.PAST_DUE}:
                sl.paid_amount = quantize_amount(sl.principal_due + sl.late_fee, plan.currency)
                sl.status = InstallmentStatus.PAID
                return sl
        raise ConflictError("All installments have already been settled or cancelled.")

    def mark_past_due(
        self,
        plan_reference: str,
        *,
        as_of: date,
        flat_late_fee: Decimal = Decimal("5.00"),
    ) -> list[InstallmentSlice]:
        """Flag overdue unpaid slices and assess a bounded flat late fee once per slice."""
        plan = self.get_plan(plan_reference)
        fee = quantize_amount(flat_late_fee, plan.currency)
        flagged: list[InstallmentSlice] = []
        for sl in plan.slices:
            if sl.status == InstallmentStatus.SCHEDULED and sl.due_date < as_of:
                sl.status = InstallmentStatus.PAST_DUE
                if sl.late_fee == Decimal("0"):
                    sl.late_fee = fee
                flagged.append(sl)
        return flagged

    def apply_partial_refund(
        self,
        plan_reference: str,
        *,
        refund_amount: Decimal,
    ) -> Decimal:
        """Apply a merchant refund backward from final installments, returning buyer cash back."""
        plan = self.get_plan(plan_reference)
        req_ref = validate_positive_amount(refund_amount, plan.currency)
        active_cap = quantize_amount(
            plan.original_principal - plan.refunded_principal, plan.currency
        )
        if req_ref > active_cap:
            raise LimitExceededError("Refund exceeds remaining active installment principal.")

        remaining_to_reduce = req_ref
        cash_refund_to_buyer = Decimal("0")
        for sl in reversed(plan.slices):
            if remaining_to_reduce <= Decimal("0"):
                break
            if sl.status == InstallmentStatus.CANCELLED_REFUNDED:
                continue

            slice_cut = min(sl.principal_due, remaining_to_reduce)
            sl.principal_due = quantize_amount(sl.principal_due - slice_cut, plan.currency)
            remaining_to_reduce = quantize_amount(remaining_to_reduce - slice_cut, plan.currency)

            if sl.paid_amount > sl.principal_due + sl.late_fee:
                excess_paid = quantize_amount(
                    sl.paid_amount - (sl.principal_due + sl.late_fee), plan.currency
                )
                sl.paid_amount = quantize_amount(sl.paid_amount - excess_paid, plan.currency)
                cash_refund_to_buyer = quantize_amount(
                    cash_refund_to_buyer + excess_paid, plan.currency
                )

            if sl.principal_due == Decimal("0") and sl.paid_amount == Decimal("0"):
                sl.status = InstallmentStatus.CANCELLED_REFUNDED

        plan.refunded_principal = quantize_amount(plan.refunded_principal + req_ref, plan.currency)
        return quantize_amount(cash_refund_to_buyer, plan.currency)
