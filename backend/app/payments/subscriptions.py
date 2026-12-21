"""Recurring subscription billing scheduler, Decimal proration, and dunning controls."""

from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ConflictError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount


class BillingInterval(StrEnum):
    """Supported recurring subscription frequencies."""

    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    ANNUAL = "annual"


class SubscriptionStatus(StrEnum):
    """Recurring billing lifecycle states."""

    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    PAUSED = "paused"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class SubscriptionPlan:
    """Immutable billing plan pricing definition."""

    plan_code: str
    name: str
    amount: Decimal
    currency: Currency
    interval: BillingInterval
    trial_days: int = 0


@dataclass(frozen=True, slots=True)
class ProrationBreakdown:
    """Exact Decimal-safe mid-cycle plan upgrade or downgrade calculation."""

    unused_old_credit: Decimal
    prorated_new_charge: Decimal
    net_adjustment: Decimal
    days_remaining: int
    total_cycle_days: int
    currency: Currency


@dataclass(frozen=True, slots=True)
class InvoiceDraft:
    """Scheduled or prorated billing invoice ready for payment execution."""

    invoice_reference: str
    subscription_reference: str
    period_start: date
    period_end: date
    amount: Decimal
    currency: Currency
    description: str


@dataclass
class SubscriptionContract:
    """Stateful subscription contract managed by RecurringBillingEngine."""

    subscription_reference: str
    customer_user_id: str
    merchant_id: str
    plan: SubscriptionPlan
    status: SubscriptionStatus
    current_period_start: date
    current_period_end: date
    dunning_attempts: int = 0
    max_dunning_attempts: int = 3
    invoices: list[InvoiceDraft] = field(default_factory=list)


def advance_billing_date(start_date: date, interval: BillingInterval) -> date:
    """Advance billing date safely across month-end and leap-year boundaries."""
    if interval == BillingInterval.DAILY:
        return start_date + timedelta(days=1)
    if interval == BillingInterval.WEEKLY:
        return start_date + timedelta(days=7)

    months_to_add = {
        BillingInterval.MONTHLY: 1,
        BillingInterval.QUARTERLY: 3,
        BillingInterval.ANNUAL: 12,
    }[interval]

    zero_month = start_date.month - 1 + months_to_add
    target_year = start_date.year + (zero_month // 12)
    target_month = (zero_month % 12) + 1
    max_day = monthrange(target_year, target_month)[1]
    return date(target_year, target_month, min(start_date.day, max_day))


class RecurringBillingEngine:
    """Handles subscription provisioning, cycle renewal, mid-cycle proration, and dunning."""

    def create_contract(
        self,
        *,
        customer_user_id: str,
        merchant_id: str,
        plan: SubscriptionPlan,
        start_date: date,
    ) -> SubscriptionContract:
        """Create a new subscription starting in TRIALING or ACTIVE status."""
        validate_positive_amount(plan.amount, plan.currency)
        if plan.trial_days > 0:
            status = SubscriptionStatus.TRIALING
            period_end = start_date + timedelta(days=plan.trial_days)
        else:
            status = SubscriptionStatus.ACTIVE
            period_end = advance_billing_date(start_date, plan.interval)

        contract = SubscriptionContract(
            subscription_reference=generate_reference("sub"),
            customer_user_id=customer_user_id,
            merchant_id=merchant_id,
            plan=plan,
            status=status,
            current_period_start=start_date,
            current_period_end=period_end,
        )
        if status == SubscriptionStatus.ACTIVE:
            contract.invoices.append(
                InvoiceDraft(
                    invoice_reference=generate_reference("inv"),
                    subscription_reference=contract.subscription_reference,
                    period_start=start_date,
                    period_end=period_end,
                    amount=quantize_amount(plan.amount, plan.currency),
                    currency=plan.currency,
                    description=f"Initial cycle for {plan.name}",
                )
            )
        return contract

    def process_renewal(
        self,
        contract: SubscriptionContract,
        *,
        as_of: date,
        payment_succeeded: bool = True,
    ) -> InvoiceDraft | None:
        """Advance cycle when due and generate invoice or trigger dunning backoff."""
        if contract.status in {SubscriptionStatus.CANCELLED, SubscriptionStatus.PAUSED}:
            raise ConflictError(
                f"Cannot renew subscription while status is '{contract.status.value}'."
            )
        if as_of < contract.current_period_end:
            return None

        if not payment_succeeded:
            contract.dunning_attempts += 1
            if contract.dunning_attempts >= contract.max_dunning_attempts:
                contract.status = SubscriptionStatus.CANCELLED
            else:
                contract.status = SubscriptionStatus.PAST_DUE
            return None

        new_start = contract.current_period_end
        new_end = advance_billing_date(new_start, contract.plan.interval)
        contract.current_period_start = new_start
        contract.current_period_end = new_end
        contract.status = SubscriptionStatus.ACTIVE
        contract.dunning_attempts = 0

        invoice = InvoiceDraft(
            invoice_reference=generate_reference("inv"),
            subscription_reference=contract.subscription_reference,
            period_start=new_start,
            period_end=new_end,
            amount=quantize_amount(contract.plan.amount, contract.plan.currency),
            currency=contract.plan.currency,
            description=f"Renewal cycle for {contract.plan.name}",
        )
        contract.invoices.append(invoice)
        return invoice

    def calculate_proration(
        self,
        *,
        contract: SubscriptionContract,
        new_plan: SubscriptionPlan,
        change_date: date,
    ) -> ProrationBreakdown:
        """Compute exact Decimal proration credit and charge on mid-cycle plan changes."""
        if new_plan.currency != contract.plan.currency:
            raise ValidationError("Plan currency switch requires cancelling and re-subscribing.")
        if change_date < contract.current_period_start or change_date > contract.current_period_end:
            raise ValidationError("Plan change date must lie within current billing period.")

        total_days = max(1, (contract.current_period_end - contract.current_period_start).days)
        remaining_days = max(0, (contract.current_period_end - change_date).days)
        fraction = Decimal(remaining_days) / Decimal(total_days)

        curr = contract.plan.currency
        unused_credit = quantize_amount(contract.plan.amount * fraction, curr)
        new_charge = quantize_amount(new_plan.amount * fraction, curr)
        net_adj = quantize_amount(new_charge - unused_credit, curr)

        return ProrationBreakdown(
            unused_old_credit=unused_credit,
            prorated_new_charge=new_charge,
            net_adjustment=net_adj,
            days_remaining=remaining_days,
            total_cycle_days=total_days,
            currency=curr,
        )

    def change_plan(
        self,
        *,
        contract: SubscriptionContract,
        new_plan: SubscriptionPlan,
        change_date: date,
    ) -> ProrationBreakdown:
        """Apply mid-cycle plan change returning proration adjustment details."""
        if contract.status == SubscriptionStatus.CANCELLED:
            raise ConflictError("Cannot change plan on a cancelled subscription.")

        proration = self.calculate_proration(
            contract=contract,
            new_plan=new_plan,
            change_date=change_date,
        )
        contract.plan = new_plan
        if proration.net_adjustment > Decimal("0"):
            contract.invoices.append(
                InvoiceDraft(
                    invoice_reference=generate_reference("inv"),
                    subscription_reference=contract.subscription_reference,
                    period_start=change_date,
                    period_end=contract.current_period_end,
                    amount=proration.net_adjustment,
                    currency=new_plan.currency,
                    description=f"Prorated upgrade to {new_plan.name}",
                )
            )
        return proration
