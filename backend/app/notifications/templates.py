"""Deterministic notification message templates across PayFlow domain events."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class RenderedNotification:
    """Rendered notification title, body, and category."""

    category: str
    title: str
    message: str


def render_payment_notification(
    *,
    payment_reference: str,
    amount: Decimal,
    currency: str,
    status: str,
    recipient_role: str = "customer",
) -> RenderedNotification:
    """Render customer or merchant message for a payment status change."""
    formatted_amount = f"{amount:.2f} {currency}"
    if status == "captured":
        if recipient_role == "merchant":
            return RenderedNotification(
                category="payment",
                title="Payment Received",
                message=f"Payment {payment_reference} for {formatted_amount} was captured.",
            )
        return RenderedNotification(
            category="payment",
            title="Payment Confirmed",
            message=f"Your payment {payment_reference} of {formatted_amount} was processed.",
        )
    if status == "failed":
        return RenderedNotification(
            category="payment",
            title="Payment Failed",
            message=f"Payment {payment_reference} for {formatted_amount} was declined or failed.",
        )
    return RenderedNotification(
        category="payment",
        title="Payment Updated",
        message=f"Payment {payment_reference} ({formatted_amount}) is now '{status}'.",
    )


def render_refund_notification(
    *,
    refund_reference: str,
    payment_reference: str,
    amount: Decimal,
    currency: str,
    status: str,
) -> RenderedNotification:
    """Render message for refund request, completion, or rejection."""
    formatted_amount = f"{amount:.2f} {currency}"
    return RenderedNotification(
        category="refund",
        title=f"Refund {status.title()}",
        message=(
            f"Refund {refund_reference} ({formatted_amount}) for payment "
            f"{payment_reference} is '{status}'."
        ),
    )


def render_settlement_notification(
    *,
    settlement_reference: str,
    net_payout_amount: Decimal,
    currency: str,
    status: str,
    failure_reason: str | None = None,
) -> RenderedNotification:
    """Render merchant payout alert for settlement execution outcome."""
    formatted_amount = f"{net_payout_amount:.2f} {currency}"
    if status == "settled":
        return RenderedNotification(
            category="settlement",
            title="Settlement Payout Completed",
            message=(
                f"Settlement {settlement_reference} for {formatted_amount} "
                "has been marked settled."
            ),
        )
    reason_text = f" Reason: {failure_reason}" if failure_reason else ""
    return RenderedNotification(
        category="settlement",
        title="Settlement Payout Failed",
        message=(
            f"Settlement {settlement_reference} for {formatted_amount} failed.{reason_text}"
        ),
    )


def render_fraud_notification(
    *,
    alert_reference: str,
    risk_score: int,
    risk_level: str,
) -> RenderedNotification:
    """Render operational alert for escalated high-risk fraud events."""
    return RenderedNotification(
        category="fraud",
        title=f"High-Risk Fraud Alert ({risk_level.upper()})",
        message=(
            f"Fraud alert {alert_reference} triggered with risk score {risk_score}/100."
        ),
    )
