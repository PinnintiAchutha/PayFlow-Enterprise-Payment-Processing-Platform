"""Repositories for Payment, Transaction, and Refund entities."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.constants import RefundStatus
from app.models.payments_wallets import Payment, Refund, Transaction
from app.repositories.base import BaseRepository


class PaymentRepository(BaseRepository[Payment]):
    """Data access and filtering for Payment records."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, Payment)

    def get_by_reference(self, payment_reference: str) -> Payment | None:
        """Fetch a payment by unique payment_reference."""
        stmt = self._base_query().where(Payment.payment_reference == payment_reference)
        return self.session.execute(stmt).scalar_one_or_none()

    def search_payments(
        self,
        *,
        merchant_id: str | None = None,
        customer_user_id: str | None = None,
        status: str | None = None,
        currency: str | None = None,
        query: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[Payment], int]:
        """Paginated search across payments scoped by optional actor/status filters."""
        filters = []
        if merchant_id:
            filters.append(Payment.merchant_id == merchant_id)
        if customer_user_id:
            filters.append(Payment.customer_user_id == customer_user_id)
        if status:
            filters.append(Payment.status == status)
        if currency:
            filters.append(Payment.currency == currency)
        if query:
            term = f"%{query.strip()}%"
            filters.append(
                or_(
                    Payment.payment_reference.ilike(term),
                    Payment.gateway_reference.ilike(term),
                    Payment.description.ilike(term),
                )
            )
        return self.list_paginated(offset=offset, limit=limit, filters=filters)


class TransactionRepository(BaseRepository[Transaction]):
    """Data access, filtering, and reconciliation queries for Transaction records."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, Transaction)

    def get_by_reference(self, transaction_reference: str) -> Transaction | None:
        """Fetch a transaction by unique transaction_reference."""
        stmt = select(Transaction).where(
            Transaction.transaction_reference == transaction_reference
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def search_transactions(
        self,
        *,
        merchant_id: str | None = None,
        customer_user_id: str | None = None,
        transaction_type: str | None = None,
        status: str | None = None,
        currency: str | None = None,
        reconciliation_status: str | None = None,
        settled: bool | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        query: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[Transaction], int]:
        """Filter and paginate financial transactions."""
        filters = []
        if merchant_id:
            filters.append(Transaction.merchant_id == merchant_id)
        if customer_user_id:
            filters.append(Transaction.customer_user_id == customer_user_id)
        if transaction_type:
            filters.append(Transaction.transaction_type == transaction_type)
        if status:
            filters.append(Transaction.status == status)
        if currency:
            filters.append(Transaction.currency == currency)
        if reconciliation_status:
            filters.append(Transaction.reconciliation_status == reconciliation_status)
        if settled is not None:
            filters.append(Transaction.settled.is_(settled))
        if date_from is not None:
            filters.append(Transaction.created_at >= date_from)
        if date_to is not None:
            filters.append(Transaction.created_at <= date_to)
        if query:
            term = f"%{query.strip()}%"
            filters.append(
                or_(
                    Transaction.transaction_reference.ilike(term),
                    Transaction.gateway_reference.ilike(term),
                    Transaction.notes.ilike(term),
                )
            )
        return self.list_paginated(offset=offset, limit=limit, filters=filters)


class RefundRepository(BaseRepository[Refund]):
    """Data access and cumulative refund calculation for Refund records."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, Refund)

    def get_by_reference(self, refund_reference: str) -> Refund | None:
        """Fetch a refund by unique refund_reference."""
        stmt = select(Refund).where(Refund.refund_reference == refund_reference)
        return self.session.execute(stmt).scalar_one_or_none()

    def total_refunded_for_payment(self, payment_id: str) -> Decimal:
        """Sum all active/completed refund amounts for a payment."""
        active_statuses = (
            RefundStatus.REQUESTED.value,
            RefundStatus.APPROVED.value,
            RefundStatus.PROCESSING.value,
            RefundStatus.COMPLETED.value,
        )
        stmt = select(func.coalesce(func.sum(Refund.amount), 0)).where(
            Refund.payment_id == payment_id,
            Refund.status.in_(active_statuses),
        )
        result = self.session.execute(stmt).scalar_one()
        return Decimal(str(result))

    def search_refunds(
        self,
        *,
        merchant_id: str | None = None,
        payment_id: str | None = None,
        requested_by: str | None = None,
        status: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[Refund], int]:
        """Paginate refunds by merchant, payment, requester, or status."""
        filters = []
        if merchant_id:
            filters.append(Refund.merchant_id == merchant_id)
        if payment_id:
            filters.append(Refund.payment_id == payment_id)
        if requested_by:
            filters.append(Refund.requested_by == requested_by)
        if status:
            filters.append(Refund.status == status)
        return self.list_paginated(offset=offset, limit=limit, filters=filters)
