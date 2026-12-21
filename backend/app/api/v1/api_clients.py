"""Developer API client key management endpoints."""

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.common import SuccessResponse
from app.schemas.users_merchants import (
    APIClientCreatedResponse,
    APIClientCreateRequest,
    APIClientResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode
from app.services.api_client_service import APIClientService

router = APIRouter(prefix="/api-clients", tags=["Developer & API Clients"])


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[APIClientCreatedResponse],
)
def create_api_client(
    payload: APIClientCreateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.API_CLIENTS_MANAGE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[APIClientCreatedResponse]:
    """Issue a new simulated API client key (raw key shown once)."""
    created = APIClientService(db).create_client(
        owner_user_id=principal.user.id,
        actor_roles=principal.roles,
        payload=payload,
    )
    return SuccessResponse(
        message="API client created. Store the raw API key securely; it will not be shown again.",
        data=created,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("", response_model=SuccessResponse[list[APIClientResponse]])
def list_api_clients(
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.API_CLIENTS_MANAGE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[list[APIClientResponse]]:
    """List API clients belonging to the authenticated caller."""
    items = APIClientService(db).list_clients(owner_user_id=principal.user.id)
    return SuccessResponse(
        message="API clients retrieved.",
        data=items,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/{client_id}/rotate", response_model=SuccessResponse[APIClientCreatedResponse])
def rotate_api_client_key(
    client_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.API_CLIENTS_MANAGE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[APIClientCreatedResponse]:
    """Rotate an active API client's secret key."""
    rotated = APIClientService(db).rotate_key(
        client_id=client_id,
        owner_user_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="API client key rotated.",
        data=rotated,
        request_id=getattr(request.state, "request_id", None),
    )


@router.delete("/{client_id}", response_model=SuccessResponse[APIClientResponse])
def revoke_api_client(
    client_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.API_CLIENTS_MANAGE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[APIClientResponse]:
    """Revoke an API client key immediately."""
    revoked = APIClientService(db).revoke_client(
        client_id=client_id,
        owner_user_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="API client revoked.",
        data=revoked,
        request_id=getattr(request.state, "request_id", None),
    )
