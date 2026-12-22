"""Webhook subscription management, dispatch simulation, retries, and DLQ endpoints."""

import threading
from dataclasses import asdict

from fastapi import APIRouter, Depends, Query, Request, status

from app.core.constants import UserRole
from app.core.exceptions import AuthorizationError
from app.notifications.dlq import WebhookDeliveryRecord, WebhookSubscriptionManager
from app.schemas.common import SuccessResponse
from app.schemas.webhooks import (
    WebhookDeliveryAttemptRequest,
    WebhookDeliveryResponse,
    WebhookDispatchRequest,
    WebhookSubscriptionCreateRequest,
    WebhookSubscriptionResponse,
    WebhookSubscriptionSecretResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/webhooks", tags=["Webhooks & Event Delivery"])

_WH_LOCK = threading.Lock()
_WH_MANAGER = WebhookSubscriptionManager()

_ADMIN_ROLES = frozenset({UserRole.SUPER_ADMIN.value, UserRole.ADMIN.value})


def reset_webhooks_for_tests() -> None:
    """Reset in-memory webhook registry & DLQ store cleanly between tests."""
    global _WH_MANAGER
    with _WH_LOCK:
        _WH_MANAGER = WebhookSubscriptionManager()


def _serialize_delivery(rec: WebhookDeliveryRecord) -> WebhookDeliveryResponse:
    return WebhookDeliveryResponse.model_validate(asdict(rec))


@router.post(
    "/subscriptions",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[WebhookSubscriptionSecretResponse],
)
def register_webhook_subscription(
    payload: WebhookSubscriptionCreateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.API_CLIENTS_MANAGE)),
) -> SuccessResponse[WebhookSubscriptionSecretResponse]:
    """Register a webhook subscriber endpoint and return its HMAC secret once."""
    with _WH_LOCK:
        sub = _WH_MANAGER.register_subscription(
            owner_user_id=principal.user.id,
            merchant_id=payload.merchant_id,
            target_url=payload.target_url,
            event_types=payload.event_types,
        )
    return SuccessResponse(
        message="Webhook subscription registered. Save signing_secret securely.",
        data=WebhookSubscriptionSecretResponse.model_validate(asdict(sub)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/subscriptions", response_model=SuccessResponse[list[WebhookSubscriptionResponse]])
def list_webhook_subscriptions(
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.API_CLIENTS_MANAGE)),
) -> SuccessResponse[list[WebhookSubscriptionResponse]]:
    """List webhook subscriptions visible to the caller (omits signing secrets)."""
    owner_filter = None if (principal.roles & _ADMIN_ROLES) else principal.user.id
    with _WH_LOCK:
        subs = _WH_MANAGER.list_subscriptions(owner_user_id=owner_filter)
    return SuccessResponse(
        message="Webhook subscriptions retrieved.",
        data=[WebhookSubscriptionResponse.model_validate(asdict(s)) for s in subs],
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/subscriptions/{subscription_reference}/rotate-secret",
    response_model=SuccessResponse[WebhookSubscriptionSecretResponse],
)
def rotate_webhook_secret(
    subscription_reference: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.API_CLIENTS_MANAGE)),
) -> SuccessResponse[WebhookSubscriptionSecretResponse]:
    """Rotate the HMAC signing secret for an owned webhook subscription."""
    with _WH_LOCK:
        sub = _WH_MANAGER.get_subscription(subscription_reference)
        if not (principal.roles & _ADMIN_ROLES) and sub.owner_user_id != principal.user.id:
            raise AuthorizationError("Cannot rotate secret for another user's subscription.")
        rotated = _WH_MANAGER.rotate_secret(subscription_reference)
    return SuccessResponse(
        message="Webhook signing secret rotated.",
        data=WebhookSubscriptionSecretResponse.model_validate(asdict(rotated)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/events/dispatch",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=SuccessResponse[list[WebhookDeliveryResponse]],
)
def enqueue_webhook_event(
    payload: WebhookDispatchRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
) -> SuccessResponse[list[WebhookDeliveryResponse]]:
    """Enqueue signed webhook deliveries across all matching active subscriptions."""
    with _WH_LOCK:
        queued = _WH_MANAGER.enqueue_event(
            event_type=payload.event_type,
            data=payload.data,
            merchant_id=payload.merchant_id,
            max_attempts=payload.max_attempts,
        )
    return SuccessResponse(
        message=f"Queued {len(queued)} signed webhook deliveries.",
        data=[_serialize_delivery(d) for d in queued],
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/deliveries/{delivery_reference}/attempt",
    response_model=SuccessResponse[WebhookDeliveryResponse],
)
def record_delivery_attempt(
    delivery_reference: str,
    payload: WebhookDeliveryAttemptRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
) -> SuccessResponse[WebhookDeliveryResponse]:
    """Simulate a delivery attempt outcome (2xx delivered, non-2xx backoff or DLQ)."""
    with _WH_LOCK:
        updated = _WH_MANAGER.record_attempt_outcome(
            delivery_reference,
            http_status=payload.http_status,
            error_message=payload.error_message,
        )
    return SuccessResponse(
        message=f"Delivery updated to '{updated.status.value}'.",
        data=_serialize_delivery(updated),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/dlq", response_model=SuccessResponse[list[WebhookDeliveryResponse]])
def list_dead_letter_deliveries(
    request: Request,
    merchant_id: str | None = Query(default=None),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
) -> SuccessResponse[list[WebhookDeliveryResponse]]:
    """Inspect exhausted webhook deliveries residing in the Dead-Letter Queue."""
    with _WH_LOCK:
        items = _WH_MANAGER.list_dead_letters(merchant_id=merchant_id)
    return SuccessResponse(
        message="Dead-letter deliveries retrieved.",
        data=[_serialize_delivery(d) for d in items],
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/dlq/{delivery_reference}/replay",
    response_model=SuccessResponse[WebhookDeliveryResponse],
)
def replay_dead_letter_delivery(
    delivery_reference: str,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
) -> SuccessResponse[WebhookDeliveryResponse]:
    """Replay a dead-lettered webhook delivery with refreshed HMAC timestamp."""
    with _WH_LOCK:
        replayed = _WH_MANAGER.replay_dead_letter(delivery_reference)
    return SuccessResponse(
        message="Dead-letter delivery re-queued cleanly.",
        data=_serialize_delivery(replayed),
        request_id=getattr(request.state, "request_id", None),
    )
