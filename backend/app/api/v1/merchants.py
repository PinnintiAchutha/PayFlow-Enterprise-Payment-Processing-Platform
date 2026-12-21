"""Merchant onboarding, profile management, and KYC verification REST endpoints."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.audit.kyc_screening import BeneficialOwner, SimulatedComplianceScreener
from app.core.constants import UserRole
from app.core.database import get_db
from app.merchants.service import MerchantService
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.users_merchants import (
    MerchantComplianceScreenRequest,
    MerchantComplianceScreenResponse,
    MerchantRegisterRequest,
    MerchantResponse,
    MerchantUpdateRequest,
    MerchantVerificationDecisionRequest,
    MerchantVerificationReviewResponse,
    MerchantVerificationSubmitRequest,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/merchants", tags=["Merchant Management"])

_PRIVILEGED_MERCHANT_READ_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.RISK_ANALYST.value,
        UserRole.AUDITOR.value,
    }
)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[MerchantResponse],
)
def register_merchant(
    payload: MerchantRegisterRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_WRITE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[MerchantResponse]:
    """Register a new merchant business profile."""
    svc = MerchantService(db)
    merchant = svc.register_merchant(principal.user.id, payload)
    return SuccessResponse(
        message="Merchant registered successfully.",
        data=svc.to_merchant_response(merchant),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("", response_model=PaginatedResponse[MerchantResponse])
def list_merchants(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: str | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None),
    query: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[MerchantResponse]:
    """List merchants visible to the authenticated user with pagination and filters."""
    svc = MerchantService(db)
    pagination = PaginationParams(page=page, page_size=page_size)

    if principal.roles & _PRIVILEGED_MERCHANT_READ_ROLES:
        merchants, total = svc.merchants.search_merchants(
            status=status_filter,
            category=category,
            query=query,
            offset=pagination.offset,
            limit=pagination.page_size,
        )
    else:
        owned = svc.merchants.list_by_owner(principal.user.id)
        if status_filter:
            owned = [m for m in owned if m.status == status_filter]
        if category:
            owned = [m for m in owned if m.business_category == category]
        if query:
            q = query.strip().lower()
            owned = [
                m
                for m in owned
                if q in m.business_name.lower()
                or q in m.legal_name.lower()
                or q in m.merchant_code.lower()
            ]
        total = len(owned)
        merchants = owned[pagination.offset : pagination.offset + pagination.page_size]

    return PaginatedResponse(
        items=[svc.to_merchant_response(m) for m in merchants],
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/{merchant_id}", response_model=SuccessResponse[MerchantResponse])
def get_merchant(
    merchant_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[MerchantResponse]:
    """Retrieve a single merchant profile."""
    svc = MerchantService(db)
    merchant = svc.get_merchant(
        merchant_id,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Merchant retrieved.",
        data=svc.to_merchant_response(merchant),
        request_id=getattr(request.state, "request_id", None),
    )


@router.patch("/{merchant_id}", response_model=SuccessResponse[MerchantResponse])
def update_merchant(
    merchant_id: str,
    payload: MerchantUpdateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_WRITE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[MerchantResponse]:
    """Update merchant business profile or settlement preferences."""
    svc = MerchantService(db)
    merchant = svc.update_merchant(
        merchant_id,
        payload,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Merchant profile updated.",
        data=svc.to_merchant_response(merchant),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/{merchant_id}/verification/submit",
    response_model=SuccessResponse[MerchantResponse],
)
def submit_merchant_verification(
    merchant_id: str,
    payload: MerchantVerificationSubmitRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_WRITE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[MerchantResponse]:
    """Submit a merchant for compliance KYC verification."""
    svc = MerchantService(db)
    merchant, _ = svc.submit_for_verification(
        merchant_id,
        payload,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Merchant verification submitted.",
        data=svc.to_merchant_response(merchant),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/{merchant_id}/verification/review",
    response_model=SuccessResponse[MerchantResponse],
)
def review_merchant_verification(
    merchant_id: str,
    payload: MerchantVerificationDecisionRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_VERIFY)),
    db: Session = Depends(get_db),
) -> SuccessResponse[MerchantResponse]:
    """Review and decide a merchant KYC verification submission."""
    svc = MerchantService(db)
    merchant, _ = svc.review_verification(
        merchant_id,
        payload,
        reviewer_id=principal.user.id,
    )
    return SuccessResponse(
        message=f"Merchant verification decision '{payload.decision}' recorded.",
        data=svc.to_merchant_response(merchant),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get(
    "/{merchant_id}/verification/reviews",
    response_model=SuccessResponse[list[MerchantVerificationReviewResponse]],
)
def list_merchant_verification_reviews(
    merchant_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[list[MerchantVerificationReviewResponse]]:
    """Retrieve verification audit history for a merchant."""
    svc = MerchantService(db)
    svc.get_merchant(merchant_id, actor_id=principal.user.id, actor_roles=principal.roles)
    reviews = svc.reviews.list_for_merchant(merchant_id)
    return SuccessResponse(
        message="Merchant verification reviews retrieved.",
        data=[MerchantVerificationReviewResponse.model_validate(r) for r in reviews],
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/compliance-screen",
    response_model=SuccessResponse[MerchantComplianceScreenResponse],
)
def run_merchant_compliance_screen(
    payload: MerchantComplianceScreenRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_VERIFY)),
) -> SuccessResponse[MerchantComplianceScreenResponse]:
    """Run simulated AML watchlist, PEP, and UBO compliance screening."""
    owners = [
        BeneficialOwner(
            full_name=owner.full_name,
            ownership_percent=owner.ownership_percent,
            country_code=owner.country_code,
            is_pep=owner.is_pep,
        )
        for owner in payload.beneficial_owners
    ]
    result = SimulatedComplianceScreener().screen_merchant_onboarding(
        legal_name=payload.legal_name,
        country_code=payload.country_code,
        beneficial_owners=owners,
    )
    return SuccessResponse(
        message="Compliance screening completed.",
        data=MerchantComplianceScreenResponse.model_validate(asdict(result)),
        request_id=getattr(request.state, "request_id", None),
    )
