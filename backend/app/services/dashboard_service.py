"""Aggregation service powering Admin, Merchant, and Customer dashboards."""

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.constants import (
    FraudAlertStatus,
    MerchantStatus,
    NotificationStatus,
    PaymentStatus,
    ReconciliationStatus,
    RefundStatus,
    RiskLevel,
    SettlementStatus,
    TransactionStatus,
    TransactionType,
)
from app.core.exceptions import AuthorizationError, NotFoundError
from app.core.money import quantize_amount
from app.models.auth import User
from app.models.finance_compliance import (
    FraudAlert,
    Notification,
    ReconciliationRecord,
    Settlement,
)
from app.models.payments_wallets import Payment, Refund, Transaction, Wallet
from app.models.users_merchants import APIClient, Merchant
from app.schemas.dashboards import (
    AdminDashboardResponse,
    CustomerDashboardResponse,
    MerchantDashboardResponse,
    MerchantSnapshotSummary,
    RecentFraudAlertSummary,
    RecentPaymentSummary,
    WalletSummaryCard,
)
from app.services.base import BaseService

_SUCCESSFUL_PAYMENT_STATUSES = (
    PaymentStatus.CAPTURED.value,
    PaymentStatus.PARTIALLY_REFUNDED.value,
    PaymentStatus.REFUNDED.value,
)


class DashboardService(BaseService):
    """Computes decimal-safe real-time metrics for all three PayFlow user portals."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)

    def get_admin_dashboard(self, *, viewer_user_id: str) -> AdminDashboardResponse:
        """Aggregate platform-wide transaction, revenue, risk, settlement, and KYC metrics."""
        total_users = int(self.session.execute(select(func.count()).select_from(User)).scalar_one())
        active_users = int(
            self.session.execute(
                select(func.count()).select_from(User).where(User.is_active.is_(True))
            ).scalar_one()
        )
        total_merchants = int(
            self.session.execute(
                select(func.count()).select_from(Merchant).where(Merchant.is_deleted.is_(False))
            ).scalar_one()
        )
        verified_merchants = int(
            self.session.execute(
                select(func.count())
                .select_from(Merchant)
                .where(
                    Merchant.is_deleted.is_(False),
                    Merchant.status == MerchantStatus.VERIFIED.value,
                )
            ).scalar_one()
        )
        pending_verification_merchants = int(
            self.session.execute(
                select(func.count())
                .select_from(Merchant)
                .where(
                    Merchant.is_deleted.is_(False),
                    Merchant.status.in_(
                        [
                            MerchantStatus.PENDING_VERIFICATION.value,
                            MerchantStatus.UNDER_REVIEW.value,
                        ]
                    ),
                )
            ).scalar_one()
        )

        total_payments = int(
            self.session.execute(
                select(func.count()).select_from(Payment).where(Payment.is_deleted.is_(False))
            ).scalar_one()
        )
        succ_count, gross_sum, fee_sum = self.session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(Payment.captured_amount), 0),
                func.coalesce(func.sum(Payment.fee_amount), 0),
            ).where(
                Payment.is_deleted.is_(False),
                Payment.status.in_(_SUCCESSFUL_PAYMENT_STATUSES),
            )
        ).one()
        failed_payments = int(
            self.session.execute(
                select(func.count())
                .select_from(Payment)
                .where(
                    Payment.is_deleted.is_(False),
                    Payment.status == PaymentStatus.FAILED.value,
                )
            ).scalar_one()
        )

        successful_payments = int(succ_count or 0)
        success_rate = (
            quantize_amount(
                (Decimal(successful_payments) / Decimal(total_payments)) * Decimal("100")
            )
            if total_payments > 0
            else Decimal("0.00")
        )

        total_refunds = int(
            self.session.execute(select(func.count()).select_from(Refund)).scalar_one()
        )
        comp_refunds, refund_sum = self.session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(Refund.amount), 0),
            ).where(Refund.status == RefundStatus.COMPLETED.value)
        ).one()

        open_fraud = int(
            self.session.execute(
                select(func.count())
                .select_from(FraudAlert)
                .where(
                    FraudAlert.status.in_(
                        [
                            FraudAlertStatus.OPEN.value,
                            FraudAlertStatus.INVESTIGATING.value,
                            FraudAlertStatus.ESCALATED.value,
                        ]
                    )
                )
            ).scalar_one()
        )
        critical_fraud = int(
            self.session.execute(
                select(func.count())
                .select_from(FraudAlert)
                .where(FraudAlert.risk_level == RiskLevel.CRITICAL.value)
            ).scalar_one()
        )

        scheduled_settlements = int(
            self.session.execute(
                select(func.count())
                .select_from(Settlement)
                .where(
                    Settlement.status.in_(
                        [SettlementStatus.SCHEDULED.value, SettlementStatus.RETRYING.value]
                    )
                )
            ).scalar_one()
        )
        settled_payout_sum = self.session.execute(
            select(func.coalesce(func.sum(Settlement.net_payout_amount), 0)).where(
                Settlement.status == SettlementStatus.SETTLED.value
            )
        ).scalar_one()

        unresolved_recon = int(
            self.session.execute(
                select(func.count())
                .select_from(ReconciliationRecord)
                .where(ReconciliationRecord.status == ReconciliationStatus.DISCREPANCY.value)
            ).scalar_one()
        )
        unread_notifications = int(
            self.session.execute(
                select(func.count())
                .select_from(Notification)
                .where(
                    Notification.user_id == viewer_user_id,
                    Notification.status == NotificationStatus.UNREAD.value,
                )
            ).scalar_one()
        )

        recent_payments = list(
            self.session.execute(
                select(Payment)
                .where(Payment.is_deleted.is_(False))
                .order_by(Payment.created_at.desc())
                .limit(10)
            ).scalars().all()
        )
        recent_alerts = list(
            self.session.execute(
                select(FraudAlert).order_by(FraudAlert.created_at.desc()).limit(10)
            ).scalars().all()
        )
        pending_merchants = list(
            self.session.execute(
                select(Merchant)
                .where(
                    Merchant.is_deleted.is_(False),
                    Merchant.status.in_(
                        [
                            MerchantStatus.PENDING_VERIFICATION.value,
                            MerchantStatus.UNDER_REVIEW.value,
                        ]
                    ),
                )
                .order_by(Merchant.created_at.desc())
                .limit(10)
            ).scalars().all()
        )

        return AdminDashboardResponse(
            total_users=total_users,
            active_users=active_users,
            total_merchants=total_merchants,
            verified_merchants=verified_merchants,
            pending_verification_merchants=pending_verification_merchants,
            total_payments=total_payments,
            successful_payments=successful_payments,
            failed_payments=failed_payments,
            payment_success_rate_percent=success_rate,
            gross_payment_volume=quantize_amount(str(gross_sum)),
            simulated_platform_revenue=quantize_amount(str(fee_sum)),
            total_refunds=total_refunds,
            completed_refunds=int(comp_refunds or 0),
            refund_volume=quantize_amount(str(refund_sum)),
            open_fraud_alerts=open_fraud,
            critical_fraud_alerts=critical_fraud,
            scheduled_settlements=scheduled_settlements,
            settled_payout_volume=quantize_amount(str(settled_payout_sum)),
            unresolved_reconciliations=unresolved_recon,
            unread_notifications=unread_notifications,
            recent_payments=[RecentPaymentSummary.model_validate(p) for p in recent_payments],
            recent_fraud_alerts=[RecentFraudAlertSummary.model_validate(a) for a in recent_alerts],
            pending_merchants=[
                MerchantSnapshotSummary.model_validate(m) for m in pending_merchants
            ],
        )

    def get_merchant_dashboard(
        self,
        *,
        owner_user_id: str,
        merchant_id: str | None = None,
        is_privileged_viewer: bool = False,
    ) -> MerchantDashboardResponse:
        """Aggregate dashboard metrics for the active merchant (or owned primary merchant)."""
        if merchant_id is not None:
            merchant = self.session.execute(
                select(Merchant).where(Merchant.id == merchant_id, Merchant.is_deleted.is_(False))
            ).scalar_one_or_none()
            if merchant is None:
                raise NotFoundError("Merchant not found.", details={"merchant_id": merchant_id})
            if not is_privileged_viewer and merchant.owner_user_id != owner_user_id:
                raise AuthorizationError("Cannot access another merchant's dashboard.")
            owned_count = int(
                self.session.execute(
                    select(func.count())
                    .select_from(Merchant)
                    .where(
                        Merchant.owner_user_id == merchant.owner_user_id,
                        Merchant.is_deleted.is_(False),
                    )
                ).scalar_one()
            )
        else:
            owned = list(
                self.session.execute(
                    select(Merchant)
                    .where(
                        Merchant.owner_user_id == owner_user_id,
                        Merchant.is_deleted.is_(False),
                    )
                    .order_by(Merchant.created_at.asc())
                ).scalars().all()
            )
            owned_count = len(owned)
            merchant = owned[0] if owned else None

        unread_notifications = int(
            self.session.execute(
                select(func.count())
                .select_from(Notification)
                .where(
                    Notification.user_id == owner_user_id,
                    Notification.status == NotificationStatus.UNREAD.value,
                )
            ).scalar_one()
        )

        if merchant is None:
            return MerchantDashboardResponse(
                merchant=None,
                owned_merchants_count=0,
                total_payments=0,
                successful_payments=0,
                failed_payments=0,
                gross_sales_volume=Decimal("0.00"),
                platform_fees_paid=Decimal("0.00"),
                net_sales_volume=Decimal("0.00"),
                total_refunds=0,
                refund_volume=Decimal("0.00"),
                unsettled_transactions_count=0,
                unsettled_net_amount=Decimal("0.00"),
                settled_payout_volume=Decimal("0.00"),
                active_api_clients_count=0,
                unread_notifications=unread_notifications,
            )

        total_payments = int(
            self.session.execute(
                select(func.count())
                .select_from(Payment)
                .where(Payment.merchant_id == merchant.id, Payment.is_deleted.is_(False))
            ).scalar_one()
        )
        succ_count, gross_sum, fee_sum, net_sum = self.session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(Payment.captured_amount), 0),
                func.coalesce(func.sum(Payment.fee_amount), 0),
                func.coalesce(func.sum(Payment.net_amount), 0),
            ).where(
                Payment.merchant_id == merchant.id,
                Payment.is_deleted.is_(False),
                Payment.status.in_(_SUCCESSFUL_PAYMENT_STATUSES),
            )
        ).one()
        failed_payments = int(
            self.session.execute(
                select(func.count())
                .select_from(Payment)
                .where(
                    Payment.merchant_id == merchant.id,
                    Payment.is_deleted.is_(False),
                    Payment.status == PaymentStatus.FAILED.value,
                )
            ).scalar_one()
        )

        total_refunds, refund_sum = self.session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(Refund.amount), 0),
            ).where(
                Refund.merchant_id == merchant.id,
                Refund.status == RefundStatus.COMPLETED.value,
            )
        ).one()

        unsettled_pay_count, unsettled_pay_net = self.session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(Transaction.net_amount), 0),
            ).where(
                Transaction.merchant_id == merchant.id,
                Transaction.settled.is_(False),
                Transaction.status == TransactionStatus.COMPLETED.value,
                Transaction.transaction_type == TransactionType.PAYMENT.value,
            )
        ).one()
        unsettled_ref_count, unsettled_ref_amt = self.session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(Transaction.amount), 0),
            ).where(
                Transaction.merchant_id == merchant.id,
                Transaction.settled.is_(False),
                Transaction.status == TransactionStatus.COMPLETED.value,
                Transaction.transaction_type == TransactionType.REFUND.value,
            )
        ).one()

        unsettled_net = quantize_amount(
            Decimal(str(unsettled_pay_net)) - Decimal(str(unsettled_ref_amt))
        )

        settled_payout_sum = self.session.execute(
            select(func.coalesce(func.sum(Settlement.net_payout_amount), 0)).where(
                Settlement.merchant_id == merchant.id,
                Settlement.status == SettlementStatus.SETTLED.value,
            )
        ).scalar_one()

        active_clients = int(
            self.session.execute(
                select(func.count())
                .select_from(APIClient)
                .where(
                    APIClient.merchant_id == merchant.id,
                    APIClient.is_active.is_(True),
                    APIClient.is_deleted.is_(False),
                )
            ).scalar_one()
        )

        recent_payments = list(
            self.session.execute(
                select(Payment)
                .where(Payment.merchant_id == merchant.id, Payment.is_deleted.is_(False))
                .order_by(Payment.created_at.desc())
                .limit(10)
            ).scalars().all()
        )
        recent_alerts = list(
            self.session.execute(
                select(FraudAlert)
                .where(FraudAlert.merchant_id == merchant.id)
                .order_by(FraudAlert.created_at.desc())
                .limit(10)
            ).scalars().all()
        )

        return MerchantDashboardResponse(
            merchant=MerchantSnapshotSummary.model_validate(merchant),
            owned_merchants_count=owned_count,
            total_payments=total_payments,
            successful_payments=int(succ_count or 0),
            failed_payments=failed_payments,
            gross_sales_volume=quantize_amount(str(gross_sum)),
            platform_fees_paid=quantize_amount(str(fee_sum)),
            net_sales_volume=quantize_amount(str(net_sum)),
            total_refunds=int(total_refunds or 0),
            refund_volume=quantize_amount(str(refund_sum)),
            unsettled_transactions_count=(
                int(unsettled_pay_count or 0) + int(unsettled_ref_count or 0)
            ),
            unsettled_net_amount=max(Decimal("0.00"), unsettled_net),
            settled_payout_volume=quantize_amount(str(settled_payout_sum)),
            active_api_clients_count=active_clients,
            unread_notifications=unread_notifications,
            recent_payments=[RecentPaymentSummary.model_validate(p) for p in recent_payments],
            recent_alerts=[RecentFraudAlertSummary.model_validate(a) for a in recent_alerts],
        )

    def get_customer_dashboard(self, *, customer_user_id: str) -> CustomerDashboardResponse:
        """Aggregate customer wallet balances, spending, refunds, and recent payments."""
        total_payments = int(
            self.session.execute(
                select(func.count())
                .select_from(Payment)
                .where(
                    Payment.customer_user_id == customer_user_id,
                    Payment.is_deleted.is_(False),
                )
            ).scalar_one()
        )
        succ_count, spent_sum = self.session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(Payment.captured_amount), 0),
            ).where(
                Payment.customer_user_id == customer_user_id,
                Payment.is_deleted.is_(False),
                Payment.status.in_(_SUCCESSFUL_PAYMENT_STATUSES),
            )
        ).one()
        failed_payments = int(
            self.session.execute(
                select(func.count())
                .select_from(Payment)
                .where(
                    Payment.customer_user_id == customer_user_id,
                    Payment.is_deleted.is_(False),
                    Payment.status == PaymentStatus.FAILED.value,
                )
            ).scalar_one()
        )

        ref_count, ref_sum = self.session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(Refund.amount), 0),
            )
            .join(Payment, Refund.payment_id == Payment.id)
            .where(
                Payment.customer_user_id == customer_user_id,
                Refund.status == RefundStatus.COMPLETED.value,
            )
        ).one()

        wallets = list(
            self.session.execute(
                select(Wallet)
                .where(Wallet.owner_user_id == customer_user_id)
                .order_by(Wallet.created_at.asc())
            ).scalars().all()
        )
        total_wallet_avail = sum(
            (w.available_balance for w in wallets),
            start=Decimal("0.0000"),
        )

        unread_notifications = int(
            self.session.execute(
                select(func.count())
                .select_from(Notification)
                .where(
                    Notification.user_id == customer_user_id,
                    Notification.status == NotificationStatus.UNREAD.value,
                )
            ).scalar_one()
        )
        recent_payments = list(
            self.session.execute(
                select(Payment)
                .where(
                    Payment.customer_user_id == customer_user_id,
                    Payment.is_deleted.is_(False),
                )
                .order_by(Payment.created_at.desc())
                .limit(10)
            ).scalars().all()
        )

        return CustomerDashboardResponse(
            total_payments=total_payments,
            successful_payments=int(succ_count or 0),
            failed_payments=failed_payments,
            total_spent_amount=quantize_amount(str(spent_sum)),
            total_refunds=int(ref_count or 0),
            total_refunded_amount=quantize_amount(str(ref_sum)),
            total_wallet_available_balance=quantize_amount(total_wallet_avail),
            unread_notifications=unread_notifications,
            wallets=[WalletSummaryCard.model_validate(w) for w in wallets],
            recent_payments=[RecentPaymentSummary.model_validate(p) for p in recent_payments],
        )
