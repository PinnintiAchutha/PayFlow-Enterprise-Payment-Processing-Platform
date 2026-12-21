"""Standardized API response envelopes, pagination, and shared value schemas."""

from datetime import UTC, datetime
from decimal import Decimal
from math import ceil
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.constants import Currency


class PayFlowBaseSchema(BaseModel):
    """Base schema with strict ORM compatibility and decimal JSON serialization."""

    model_config = ConfigDict(
        from_attributes=True,
        populate_by_name=True,
        str_strip_whitespace=True,
    )


class ErrorDetail(PayFlowBaseSchema):
    """Machine-readable error payload."""

    error_code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ErrorResponse(PayFlowBaseSchema):
    """Standard error envelope returned by all API endpoints."""

    success: bool = False
    error: ErrorDetail


class SuccessResponse[T](PayFlowBaseSchema):
    """Standard single-resource API envelope."""

    success: bool = True
    message: str = "OK"
    data: T
    request_id: str | None = None


class PaginationParams(PayFlowBaseSchema):
    """Validated query parameters for paginated list endpoints."""

    page: int = Field(default=1, ge=1, le=10000)
    page_size: int = Field(default=20, ge=1, le=100)

    @property
    def offset(self) -> int:
        """Calculate SQL offset for current page."""
        return (self.page - 1) * self.page_size


class PaginationMeta(PayFlowBaseSchema):
    """Pagination metadata returned alongside list items."""

    page: int
    page_size: int
    total_items: int
    total_pages: int
    has_next: bool
    has_previous: bool

    @classmethod
    def build(cls, *, page: int, page_size: int, total_items: int) -> "PaginationMeta":
        """Construct PaginationMeta safely from counts."""
        total_pages = ceil(total_items / page_size) if total_items > 0 else 0
        return cls(
            page=page,
            page_size=page_size,
            total_items=total_items,
            total_pages=total_pages,
            has_next=page < total_pages,
            has_previous=page > 1 and total_pages > 0,
        )


class PaginatedResponse[T](PayFlowBaseSchema):
    """Standard paginated collection envelope."""

    success: bool = True
    items: list[T]
    meta: PaginationMeta
    request_id: str | None = None


class MoneyAmountSchema(PayFlowBaseSchema):
    """Decimal-safe monetary representation."""

    amount: Decimal = Field(..., decimal_places=4)
    currency: Currency = Currency.USD


class HealthCheckResponse(PayFlowBaseSchema):
    """System health and dependency status payload."""

    status: str
    service: str
    version: str
    environment: str
    database: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
