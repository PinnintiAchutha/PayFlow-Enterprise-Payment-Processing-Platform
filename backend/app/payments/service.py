"""Core Payment Processing Service orchestrating authorization, capture, cancel, and idempotency."""

import json
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import (
    MAX_SINGLE_PAYMENT_AMOUNT,
    MIN_PAYMENT_AMOUNT,
    Currency,
    MerchantStatus,
    PaymentStatus,
    TransactionStatus,
    TransactionType,
    UserRole,
)
from app.core.exceptions import (
    AuthorizationError,
    ComplianceViolationError,
    FraudBlockedError,
    ValidationError,
)
from app.core.identifiers import generate_reference
from app.core.money import calculate_fee, quantize_amount, validate_positive_amount
from app.fraud.service import FraudService
from app.models.payments_wallets import Payment, Transaction
from app.models.users_merchants import Merchant
from app.notifications.service import NotificationService
from app.payments.gateway import GatewayAuthRequest, SimulatedPaymentGateway
from app.payments.idempotency import IdempotencyService
from app.payments.state_machine import PaymentStateMachine
from app.repositories.payments import PaymentRepository, TransactionRepository
from app.repositories.users_merchants import MerchantRepository
from app.schemas.payments import (
    PaymentCancelRequest,
    PaymentCaptureRequest,
    PaymentInitiateRequest,
    PaymentResponse,
)
from app.services.base import BaseService
from app.services.ledger_service import LedgerService

_PRIVILEGED_PAYMENT_READ_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.RISK_ANALYST.value,
        UserRole.AUDITOR.value,
    }
)


class PaymentService(BaseService):
    """Coordinates simulated payment lifecycle, fees, transactions, and idempotency."""

    def __init__(
        self,
        session: Session,
        *,
        settings: Settings | None = None,
        gateway: SimulatedPaymentGateway | None = None,
    ) -> None:
        super().__init__(session)
        self.settings = settings or get_settings()
        self.gateway = gateway or SimulatedPaymentGateway()
        self.payments = PaymentRepository(session)
        self.transactions = TransactionRepository(session)
        self.merchants = MerchantRepository(session)
        self.idempotency = IdempotencyService(session)

    def _compute_fees(
        self, amount: Decimal, merchant: Merchant, currency: str
    ) -> tuple[Decimal, Decimal]:
        curr = Currency(currency)
        rate = (
            merchant.custom_fee_rate
            if merchant.custom_fee_rate is not None
            else self.settings.platform_fee_rate
        )
        fixed = (
            merchant.custom_fixed_fee
            if merchant.custom_fixed_fee is not None
            else self.settings.platform_fixed_fee
        )
        fee = calculate_fee(amount, rate, fixed, curr)
        if fee >= amount:
            fee = quantize_amount(amount * Decimal("0.10"), curr)
        net = quantize_amount(amount - fee, curr)
        return fee, net

    def _extract_last4(self, token: str | None) -> str | None:
        if not token:
            return None
        digits = "".join(ch for ch in token if ch.isdigit())
        if len(digits) >= 4:
            return digits[-4:]
        return token[-4:] if len(token) >= 4 else token

    def _assert_can_mutate_payment(
        self, payment: Payment, actor_id: str, actor_roles: frozenset[str]
    ) -> None:
        admin_roles = {
            UserRole.SUPER_ADMIN.value,
            UserRole.ADMIN.value,
            UserRole.FINANCE_OPERATOR.value,
        }
        if actor_roles & admin_roles:
            return
        merchant = self.merchants.get_by_id(payment.merchant_id)
        if merchant is not None and merchant.owner_user_id == actor_id:
            return
        if payment.customer_user_id == actor_id:
            return
        raise AuthorizationError("You are not authorized to modify this payment.")

    def initiate_payment(
        self,
        *,
        customer_user_id: str,
        payload: PaymentInitiateRequest,
        idempotency_key: str | None = None,
        endpoint: str = "/api/v1/payments",
    ) -> tuple[PaymentResponse, bool]:
        """Initiate, authorize, and optionally capture a simulated payment.

        Returns ``(PaymentResponse, was_replayed)``.
        """
        raw_payload = payload.model_dump(mode="json")
        if idempotency_key:
            cached = self.idempotency.check_or_replay(
                actor_id=customer_user_id,
                endpoint=endpoint,
                idempotency_key=idempotency_key,
                request_payload=raw_payload,
            )
            if cached is not None:
                return PaymentResponse.model_validate(cached.body), True

        merchant = self.merchants.get_or_404(payload.merchant_id, resource_name="Merchant")
        if merchant.status != MerchantStatus.VERIFIED.value:
            raise ComplianceViolationError(
                "Payments can only be processed for verified merchants.",
                details={"merchant_id": merchant.id, "merchant_status": merchant.status},
            )

        amount = validate_positive_amount(
            payload.amount,
            payload.currency,
            min_amount=MIN_PAYMENT_AMOUNT,
            max_amount=MAX_SINGLE_PAYMENT_AMOUNT,
        )
        fee_amount, net_amount = self._compute_fees(amount, merchant, payload.currency.value)
        payment_ref = generate_reference("pay")

        fraud_service = FraudService(self.session, settings=self.settings)
        risk_eval, _ = fraud_service.evaluate_payment_risk(
            amount=amount,
            currency=payload.currency.value,
            merchant_id=merchant.id,
            customer_user_id=customer_user_id,
            payment_method=payload.payment_method.value,
            persist_alert=False,
        )

        if risk_eval.recommended_action == "block":
            blocked_payment = Payment(
                payment_reference=payment_ref,
                idempotency_key=idempotency_key,
                merchant_id=merchant.id,
                customer_user_id=customer_user_id,
                wallet_id=payload.wallet_id,
                amount=amount,
                fee_amount=Decimal("0.0000"),
                net_amount=Decimal("0.0000"),
                captured_amount=Decimal("0.0000"),
                refunded_amount=Decimal("0.0000"),
                currency=payload.currency.value,
                payment_method=payload.payment_method.value,
                simulated_instrument_last4=self._extract_last4(payload.simulated_token),
                status=PaymentStatus.FAILED.value,
                failure_code="FRAUD_BLOCKED",
                failure_reason="Payment blocked by automated fraud and risk controls.",
                description=payload.description,
                metadata_json=json.dumps(payload.metadata, default=str),
            )
            self.payments.create(blocked_payment)
            alert = fraud_service.create_alert_from_evaluation(
                evaluation=risk_eval,
                merchant_id=merchant.id,
                user_id=customer_user_id,
                payment_id=blocked_payment.id,
            )
            self.session.commit()
            raise FraudBlockedError(
                "Payment blocked by automated fraud and risk controls.",
                details={
                    "payment_reference": blocked_payment.payment_reference,
                    "alert_reference": alert.alert_reference,
                    "risk_score": risk_eval.score,
                    "risk_level": risk_eval.risk_level.value,
                    "triggered_rules": [rule.rule_code for rule in risk_eval.triggered_rules],
                },
            )

        payment = Payment(
            payment_reference=payment_ref,
            idempotency_key=idempotency_key,
            merchant_id=merchant.id,
            customer_user_id=customer_user_id,
            wallet_id=payload.wallet_id,
            amount=amount,
            fee_amount=fee_amount,
            net_amount=net_amount,
            captured_amount=Decimal("0.0000"),
            refunded_amount=Decimal("0.0000"),
            currency=payload.currency.value,
            payment_method=payload.payment_method.value,
            simulated_instrument_last4=self._extract_last4(payload.simulated_token),
            status=PaymentStatus.INITIATED.value,
            description=payload.description,
            metadata_json=json.dumps(payload.metadata, default=str),
        )
        self.payments.create(payment)
        if risk_eval.recommended_action == "review":
            fraud_service.create_alert_from_evaluation(
                evaluation=risk_eval,
                merchant_id=merchant.id,
                user_id=customer_user_id,
                payment_id=payment.id,
            )

        auth_res = self.gateway.authorize(
            GatewayAuthRequest(
                payment_reference=payment_ref,
                merchant_code=merchant.merchant_code,
                amount=amount,
                currency=payload.currency,
                payment_method=payload.payment_method,
                simulated_token=payload.simulated_token,
                simulate_outcome=payload.simulate_outcome,
            )
        )

        now = datetime.now(UTC)
        if not auth_res.approved:
            PaymentStateMachine.assert_transition(payment.status, PaymentStatus.FAILED)
            payment.status = PaymentStatus.FAILED.value
            payment.gateway_reference = auth_res.gateway_reference
            payment.failure_code = auth_res.reason_code
            payment.failure_reason = auth_res.reason_message
            self.payments.save(payment)

            tx = Transaction(
                transaction_reference=generate_reference("txn"),
                payment_id=payment.id,
                merchant_id=merchant.id,
                customer_user_id=customer_user_id,
                transaction_type=TransactionType.PAYMENT.value,
                status=TransactionStatus.FAILED.value,
                amount=amount,
                fee_amount=Decimal("0.0000"),
                net_amount=Decimal("0.0000"),
                currency=payload.currency.value,
                gateway_reference=auth_res.gateway_reference,
                notes=auth_res.reason_message or "Authorization declined",
            )
            self.transactions.create(tx)
            NotificationService(self.session).notify_payment_status(
                customer_user_id=customer_user_id,
                merchant_owner_user_id=merchant.owner_user_id,
                merchant_id=merchant.id,
                payment_reference=payment.payment_reference,
                amount=amount,
                currency=payload.currency.value,
                status=payment.status,
            )
        else:
            PaymentStateMachine.assert_transition(payment.status, PaymentStatus.AUTHORIZED)
            payment.status = PaymentStatus.AUTHORIZED.value
            payment.gateway_reference = auth_res.gateway_reference
            payment.authorized_at = now

            if payload.auto_capture:
                cap_res = self.gateway.capture(
                    gateway_auth_ref=auth_res.gateway_reference,
                    amount=amount,
                )
                if cap_res.approved:
                    PaymentStateMachine.assert_transition(payment.status, PaymentStatus.CAPTURED)
                    payment.status = PaymentStatus.CAPTURED.value
                    payment.captured_amount = amount
                    payment.captured_at = datetime.now(UTC)
                    payment.gateway_reference = cap_res.gateway_reference
                    tx_status = TransactionStatus.COMPLETED.value
                else:
                    payment.status = PaymentStatus.FAILED.value
                    payment.failure_code = cap_res.reason_code
                    payment.failure_reason = cap_res.reason_message
                    tx_status = TransactionStatus.FAILED.value
            else:
                tx_status = TransactionStatus.PENDING.value

            self.payments.save(payment)
            is_completed = tx_status == TransactionStatus.COMPLETED.value
            tx = Transaction(
                transaction_reference=generate_reference("txn"),
                payment_id=payment.id,
                merchant_id=merchant.id,
                customer_user_id=customer_user_id,
                transaction_type=TransactionType.PAYMENT.value,
                status=tx_status,
                amount=amount,
                fee_amount=fee_amount if is_completed else Decimal("0.0000"),
                net_amount=net_amount if is_completed else Decimal("0.0000"),
                currency=payload.currency.value,
                gateway_reference=payment.gateway_reference,
                notes=payload.description,
            )
            self.transactions.create(tx)
            if is_completed:
                LedgerService(self.session).record_payment_capture_journal(
                    payment_reference=payment.payment_reference,
                    gross_amount=amount,
                    fee_amount=fee_amount,
                    net_amount=net_amount,
                    currency=payload.currency,
                    commit=False,
                )
            NotificationService(self.session).notify_payment_status(
                customer_user_id=customer_user_id,
                merchant_owner_user_id=merchant.owner_user_id,
                merchant_id=merchant.id,
                payment_reference=payment.payment_reference,
                amount=amount,
                currency=payload.currency.value,
                status=payment.status,
            )

        response = PaymentResponse.model_validate(payment)
        if idempotency_key:
            self.idempotency.save_response(
                actor_id=customer_user_id,
                endpoint=endpoint,
                idempotency_key=idempotency_key,
                request_payload=raw_payload,
                status_code=201,
                response_body=response.model_dump(mode="json"),
                resource_reference=payment.payment_reference,
            )

        self.session.commit()
        return response, False

    def capture_payment(
        self,
        payment_id: str,
        payload: PaymentCaptureRequest,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
    ) -> PaymentResponse:
        """Capture an authorized payment (full or partial capture)."""
        payment = self.payments.get_or_404(payment_id, resource_name="Payment")
        self._assert_can_mutate_payment(payment, actor_id, actor_roles)
        PaymentStateMachine.assert_transition(payment.status, PaymentStatus.CAPTURED)

        capture_amount = payload.amount if payload.amount is not None else payment.amount
        if capture_amount > payment.amount:
            raise ValidationError(
                "Capture amount cannot exceed original authorized payment amount.",
                details={
                    "authorized_amount": str(payment.amount),
                    "requested_capture": str(capture_amount),
                },
            )

        merchant = self.merchants.get_or_404(payment.merchant_id, resource_name="Merchant")
        fee_amount, net_amount = self._compute_fees(capture_amount, merchant, payment.currency)

        cap_res = self.gateway.capture(
            gateway_auth_ref=payment.gateway_reference or payment.payment_reference,
            amount=capture_amount,
        )
        if not cap_res.approved:
            payment.status = PaymentStatus.FAILED.value
            payment.failure_code = cap_res.reason_code
            payment.failure_reason = cap_res.reason_message
            self.payments.save(payment)
            self.session.commit()
            return PaymentResponse.model_validate(payment)

        payment.status = PaymentStatus.CAPTURED.value
        payment.captured_amount = capture_amount
        payment.fee_amount = fee_amount
        payment.net_amount = net_amount
        payment.captured_at = datetime.now(UTC)
        payment.gateway_reference = cap_res.gateway_reference
        payment.version += 1
        self.payments.save(payment)

        existing_tx = self.session.execute(
            select(Transaction).where(Transaction.payment_id == payment.id)
        ).scalar_one_or_none()
        if existing_tx is not None:
            existing_tx.status = TransactionStatus.COMPLETED.value
            existing_tx.amount = capture_amount
            existing_tx.fee_amount = fee_amount
            existing_tx.net_amount = net_amount
            existing_tx.gateway_reference = cap_res.gateway_reference
            self.transactions.save(existing_tx)

        LedgerService(self.session).record_payment_capture_journal(
            payment_reference=payment.payment_reference,
            gross_amount=capture_amount,
            fee_amount=fee_amount,
            net_amount=net_amount,
            currency=Currency(payment.currency),
            commit=False,
        )
        NotificationService(self.session).notify_payment_status(
            customer_user_id=payment.customer_user_id,
            merchant_owner_user_id=merchant.owner_user_id,
            merchant_id=merchant.id,
            payment_reference=payment.payment_reference,
            amount=capture_amount,
            currency=payment.currency,
            status=payment.status,
        )

        self.session.commit()
        return PaymentResponse.model_validate(payment)

    def cancel_payment(
        self,
        payment_id: str,
        payload: PaymentCancelRequest,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
    ) -> PaymentResponse:
        """Void/cancel an initiated or uncaptured authorized payment."""
        payment = self.payments.get_or_404(payment_id, resource_name="Payment")
        self._assert_can_mutate_payment(payment, actor_id, actor_roles)
        PaymentStateMachine.assert_transition(payment.status, PaymentStatus.CANCELLED)

        void_res = self.gateway.void(
            gateway_auth_ref=payment.gateway_reference or payment.payment_reference,
            amount=payment.amount,
        )
        payment.status = PaymentStatus.CANCELLED.value
        payment.cancelled_at = datetime.now(UTC)
        payment.failure_reason = payload.reason
        payment.gateway_reference = void_res.gateway_reference
        payment.version += 1
        self.payments.save(payment)

        existing_tx = self.session.execute(
            select(Transaction).where(Transaction.payment_id == payment.id)
        ).scalar_one_or_none()
        if existing_tx is not None:
            existing_tx.status = TransactionStatus.CANCELLED.value
            existing_tx.notes = payload.reason
            self.transactions.save(existing_tx)

        self.session.commit()
        return PaymentResponse.model_validate(payment)

    def get_payment(
        self, payment_id: str, *, actor_id: str, actor_roles: frozenset[str]
    ) -> PaymentResponse:
        """Retrieve a payment if caller is the customer, merchant owner, or privileged staff."""
        payment = self.payments.get_or_404(payment_id, resource_name="Payment")
        if actor_roles & _PRIVILEGED_PAYMENT_READ_ROLES:
            return PaymentResponse.model_validate(payment)
        merchant = self.merchants.get_by_id(payment.merchant_id)
        if payment.customer_user_id == actor_id or (
            merchant is not None and merchant.owner_user_id == actor_id
        ):
            return PaymentResponse.model_validate(payment)
        raise AuthorizationError("You do not have permission to view this payment.")
