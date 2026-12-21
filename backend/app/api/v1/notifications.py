"""In-app notification retrieval, unread badge count, read/archive, and dispatch endpoints."""

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.constants import NotificationStatus, UserRole
from app.core.database import get_db
from app.notifications.service import NotificationService
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.notifications import (
    NotificationBulkReadResponse,
    NotificationResponse,
    NotificationSendRequest,
    NotificationUnreadCountResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions, require_roles
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/notifications", tags=["Notification Management"])


@router.get("", response_model=PaginatedResponse[NotificationResponse])
def list_notifications(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: NotificationStatus | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.NOTIFICATIONS_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[NotificationResponse]:
    """List paginated notifications belonging to the authenticated caller."""
    pagination = PaginationParams(page=page, page_size=page_size)
    items, total = NotificationService(db).list_user_notifications(
        user_id=principal.user.id,
        offset=pagination.offset,
        limit=pagination.page_size,
        status=status_filter,
        category=category,
    )
    return PaginatedResponse(
        items=items,
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/unread-count", response_model=SuccessResponse[NotificationUnreadCountResponse])
def get_unread_count(
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.NOTIFICATIONS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[NotificationUnreadCountResponse]:
    """Return count of unread notifications for the caller."""
    badge = NotificationService(db).get_unread_count(principal.user.id)
    return SuccessResponse(
        message="Unread notification count retrieved.",
        data=badge,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/read-all", response_model=SuccessResponse[NotificationBulkReadResponse])
def mark_all_notifications_read(
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.NOTIFICATIONS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[NotificationBulkReadResponse]:
    """Mark all unread notifications belonging to the caller as read."""
    result = NotificationService(db).mark_all_read(actor_user_id=principal.user.id, commit=True)
    return SuccessResponse(
        message="All notifications marked read.",
        data=result,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/send",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[NotificationResponse],
)
def send_notification(
    payload: NotificationSendRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_roles(UserRole.SUPER_ADMIN, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> SuccessResponse[NotificationResponse]:
    """Dispatch a custom administrative notification to a target user."""
    sent = NotificationService(db).send_custom(payload, commit=True)
    return SuccessResponse(
        message="Notification dispatched.",
        data=sent,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/{notification_id}/read",
    response_model=SuccessResponse[NotificationResponse],
)
def mark_notification_read(
    notification_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.NOTIFICATIONS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[NotificationResponse]:
    """Mark a single notification as read."""
    updated = NotificationService(db).mark_read(
        notification_id,
        actor_user_id=principal.user.id,
        commit=True,
    )
    return SuccessResponse(
        message="Notification marked read.",
        data=updated,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/{notification_id}/archive",
    response_model=SuccessResponse[NotificationResponse],
)
def archive_notification(
    notification_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.NOTIFICATIONS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[NotificationResponse]:
    """Archive a notification owned by the caller."""
    updated = NotificationService(db).archive_notification(
        notification_id,
        actor_user_id=principal.user.id,
        commit=True,
    )
    return SuccessResponse(
        message="Notification archived.",
        data=updated,
        request_id=getattr(request.state, "request_id", None),
    )
