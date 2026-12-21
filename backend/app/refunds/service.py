"""Full and partial refund orchestration service with cumulative cap validation."""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import (
    Currency,
    PaymentStatus,
    RefundStatus,
    TransactionStatus,
    TransactionType,
    UserRole,
)
from app.core.exceptions import AuthorizationError, ConflictError, LimitExceededError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount
from app.models.payments_wallets import Payment, Refund, Transaction
from app.notifications.service import NotificationService
from app.payments.gateway import SimulatedPaymentGateway
from app.payments.state_machine import PaymentStateMachine
from app.repositories.payments import PaymentRepository, RefundRepository, TransactionRepository
from app.repositories.users_merchants import MerchantRepository
from app.schemas.refunds import (
    RefundCreateRequest,
    RefundReportResponse,
    RefundResponse,
    RefundReviewRequest,
)
from app.services.base import BaseService
from app.services.ledger_service import LedgerService

_PRIVILEGED_REFUND_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.AUDITOR.value,
    }
)


class RefundService(BaseService):
    """Validates refundable balances, executes simulated refunds, and tracks history."""

    def __init__(
        self,
        session: Session,
        *,
        gateway: SimulatedPaymentGateway | None = None,
    ) -> None:
        super().__init__(session)
        self.gateway = gateway or SimulatedPaymentGateway()
        self.payments = PaymentRepository(session)
        self.refunds = RefundRepository(session)
        self.transactions = TransactionRepository(session)
        self.merchants = MerchantRepository(session)

    def _assert_can_request_refund(
        self, payment: Payment, actor_id: str, actor_roles: frozenset[str]
    ) -> None:
        if actor_roles & {
            UserRole.SUPER_ADMIN.value,
            UserRole.ADMIN.value,
            UserRole.FINANCE_OPERATOR.value,
        }:
            return
        if payment.customer_user_id == actor_id:
            return
        merchant = self.merchants.get_by_id(payment.merchant_id)
        if merchant is not None and merchant.owner_user_id == actor_id:
            return
        raise AuthorizationError("You do not have permission to request a refund for this payment.")

    def _execute_refund(self, refund: Refund, payment: Payment, *, actor_id: str) -> None:
        gw_res = self.gateway.refund(
            gateway_capture_ref=payment.gateway_reference or payment.payment_reference,
            amount=refund.amount,
        )
        now = datetime.now(UTC)
        if not gw_res.approved:
            refund.status = RefundStatus.FAILED.value
            refund.gateway_refund_reference = gw_res.gateway_reference
            self.refunds.save(refund)
            return

        refund.status = RefundStatus.COMPLETED.value
        refund.approved_by = actor_id
        refund.gateway_refund_reference = gw_res.gateway_reference
        refund.processed_at = now
        self.refunds.save(refund)

        curr = Currency(payment.currency)
        new_refunded_total = quantize_amount(payment.refunded_amount + refund.amount, curr)
        payment.refunded_amount = new_refunded_total
        target_status = (
            PaymentStatus.REFUNDED
            if new_refunded_total >= payment.captured_amount
            else PaymentStatus.PARTIALLY_REFUNDED
        )
        PaymentStateMachine.assert_transition(payment.status, target_status)
        payment.status = target_status.value
        payment.version += 1
        self.payments.save(payment)

        self.transactions.create(
            Transaction(
                transaction_reference=generate_reference("txn"),
                payment_id=payment.id,
                merchant_id=payment.merchant_id,
                customer_user_id=payment.customer_user_id,
                transaction_type=TransactionType.REFUND.value,
                status=TransactionStatus.COMPLETED.value,
                amount=refund.amount,
                fee_amount=Decimal("0.0000"),
                net_amount=refund.amount,
                currency=payment.currency,
                gateway_reference=gw_res.gateway_reference,
                notes=f"Refund {refund.refund_reference}: {refund.reason}",
            )
        )
        LedgerService(self.session).record_refund_journal(
            refund_reference=refund.refund_reference,
            refund_amount=refund.amount,
            currency=curr,
            commit=False,
        )
        merchant = self.merchants.get_by_id(payment.merchant_id)
        NotificationService(self.session).notify_refund_status(
            customer_user_id=payment.customer_user_id,
            merchant_owner_user_id=merchant.owner_user_id if merchant else None,
            merchant_id=payment.merchant_id,
            refund_reference=refund.refund_reference,
            payment_reference=payment.payment_reference,
            amount=refund.amount,
            currency=refund.currency,
            status=refund.status,
        )

    def create_refund(
        self,
        payload: RefundCreateRequest,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
    ) -> RefundResponse:
        """Create and optionally process a full or partial refund."""
        payment = self.payments.get_or_404(payload.payment_id, resource_name="Payment")
        self._assert_can_request_refund(payment, actor_id, actor_roles)

        refundable_statuses = {
            PaymentStatus.CAPTURED.value,
            PaymentStatus.PARTIALLY_REFUNDED.value,
        }
        if payment.status not in refundable_statuses:
            raise ConflictError(
                f"Only captured or partially refunded payments can be refunded "
                f"(status='{payment.status}')."
            )

        curr = Currency(payment.currency)
        already_committed = self.refunds.total_refunded_for_payment(payment.id)
        remaining_refundable = quantize_amount(payment.captured_amount - already_committed, curr)
        if remaining_refundable <= Decimal("0"):
            raise LimitExceededError("Payment has already been fully refunded.")

        refund_amount = (
            quantize_amount(payload.amount, curr)
            if payload.amount is not None
            else remaining_refundable
        )
        if refund_amount > remaining_refundable:
            raise LimitExceededError(
                "Requested refund exceeds remaining refundable payment balance.",
                details={
                    "remaining_refundable": str(remaining_refundable),
                    "requested_refund": str(refund_amount),
                },
            )

        is_partial = refund_amount < payment.captured_amount
        refund = Refund(
            refund_reference=generate_reference("ref"),
            payment_id=payment.id,
            merchant_id=payment.merchant_id,
            requested_by=actor_id,
            amount=refund_amount,
            currency=payment.currency,
            is_partial=is_partial,
            status=RefundStatus.REQUESTED.value,
            reason=payload.reason.strip(),
        )
        self.refunds.create(refund)

        # Only finance/admin or merchant owner can auto-process immediately;
        # customers requesting auto_process also work if permitted, or wait for review.
        can_auto_execute = payload.auto_process and (
            bool(
                actor_roles
                & {
                    UserRole.SUPER_ADMIN.value,
                    UserRole.ADMIN.value,
                    UserRole.FINANCE_OPERATOR.value,
                    UserRole.MERCHANT.value,
                }
            )
        )
        if can_auto_execute:
            self._execute_refund(refund, payment, actor_id=actor_id)

        self.session.commit()
        return RefundResponse.model_validate(refund)

    def review_refund(
        self,
        refund_id: str,
        payload: RefundReviewRequest,
        *,
        reviewer_id: str,
    ) -> RefundResponse:
        """Approve or reject a pending refund request."""
        refund = self.refunds.get_or_404(refund_id, resource_name="Refund")
        if refund.status != RefundStatus.REQUESTED.value:
            raise ConflictError(f"Refund is already in '{refund.status}' state.")

        if payload.decision == "reject":
            refund.status = RefundStatus.REJECTED.value
            refund.approved_by = reviewer_id
            if payload.notes:
                refund.reason = f"{refund.reason} | Review note: {payload.notes}"
            self.refunds.save(refund)
            self.session.commit()
            return RefundResponse.model_validate(refund)

        payment = self.payments.get_or_404(refund.payment_id, resource_name="Payment")
        self._execute_refund(refund, payment, actor_id=reviewer_id)
        self.session.commit()
        return RefundResponse.model_validate(refund)

    def list_refunds(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        merchant_id: str | None = None,
        payment_id: str | None = None,
        status: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[RefundResponse], int]:
        """List refunds scoped by actor role."""
        if actor_roles & _PRIVILEGED_REFUND_ROLES:
            rows, total = self.refunds.search_refunds(
                merchant_id=merchant_id,
                payment_id=payment_id,
                status=status,
                offset=offset,
                limit=limit,
            )
        elif UserRole.MERCHANT.value in actor_roles:
            owned = {m.id for m in self.merchants.list_by_owner(actor_id)}
            target_merchant = merchant_id if merchant_id in owned else (
                next(iter(owned)) if not merchant_id and owned else None
            )
            if target_merchant is None:
                return [], 0
            rows, total = self.refunds.search_refunds(
                merchant_id=target_merchant,
                payment_id=payment_id,
                status=status,
                offset=offset,
                limit=limit,
            )
        else:
            rows, total = self.refunds.search_refunds(
                requested_by=actor_id,
                payment_id=payment_id,
                status=status,
                offset=offset,
                limit=limit,
            )
        return [RefundResponse.model_validate(r) for r in rows], total

    def generate_report(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        merchant_id: str | None = None,
    ) -> RefundReportResponse:
        """Build refund summary analytics report."""
        items, _ = self.list_refunds(
            actor_id=actor_id,
            actor_roles=actor_roles,
            merchant_id=merchant_id,
            offset=0,
            limit=5000,
        )
        completed = [r for r in items if r.status == RefundStatus.COMPLETED.value]
        rejected = [r for r in items if r.status == RefundStatus.REJECTED.value]
        pending = [r for r in items if r.status == RefundStatus.REQUESTED.value]
        return RefundReportResponse(
            total_refunds=len(items),
            completed_refunds=len(completed),
            rejected_refunds=len(rejected),
            pending_refunds=len(pending),
            partial_refund_count=sum(1 for r in completed if r.is_partial),
            full_refund_count=sum(1 for r in completed if not r.is_partial),
            total_refunded_amount=sum((r.amount for r in completed), Decimal("0.0000")),
        )
