"""Unit tests for exceptions, common response schemas, and HTTP error middleware."""

from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.exceptions import (
    AccountLockedError,
    AuthorizationError,
    FraudBlockedError,
    IdempotencyConflictError,
    InsufficientFundsError,
    NotFoundError,
)
from app.middleware.error_handler import register_exception_handlers
from app.middleware.request_context import RequestContextMiddleware
from app.schemas.common import PaginationMeta, PaginationParams, SuccessResponse


def test_exception_serialization_and_status_codes() -> None:
    """Custom exceptions must expose predictable status codes and JSON payloads."""
    err = InsufficientFundsError(
        "Wallet balance too low",
        details={"available": "10.00", "requested": "25.00"},
    )
    assert err.status_code == 400
    assert err.error_code == "INSUFFICIENT_FUNDS"
    assert err.to_dict()["details"]["requested"] == "25.00"

    assert AccountLockedError().status_code == 423
    assert AuthorizationError().status_code == 403
    assert FraudBlockedError().status_code == 403
    assert IdempotencyConflictError().status_code == 409


def test_pagination_meta_calculations() -> None:
    """PaginationMeta should accurately compute pages and navigation flags."""
    params = PaginationParams(page=2, page_size=15)
    assert params.offset == 15

    meta = PaginationMeta.build(page=2, page_size=15, total_items=40)
    assert meta.total_pages == 3
    assert meta.has_next is True
    assert meta.has_previous is True

    empty_meta = PaginationMeta.build(page=1, page_size=20, total_items=0)
    assert empty_meta.total_pages == 0
    assert empty_meta.has_next is False
    assert empty_meta.has_previous is False


def test_success_response_decimal_serialization() -> None:
    """SuccessResponse should preserve Decimal precision cleanly."""

    class SamplePayload(BaseModel):
        amount: Decimal

    resp = SuccessResponse(data=SamplePayload(amount=Decimal("123.45")), request_id="req_1")
    dumped = resp.model_dump(mode="json")
    assert dumped["success"] is True
    assert dumped["data"]["amount"] == "123.45"


def test_middleware_and_exception_handlers() -> None:
    """Middleware attaches request IDs and transforms errors into standard envelopes."""
    test_app = FastAPI()
    test_app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(test_app)

    @test_app.get("/missing")
    def trigger_not_found() -> None:
        raise NotFoundError("Merchant not found", details={"merchant_id": "m_123"})

    @test_app.get("/validate/{item_id}")
    def trigger_validation(item_id: int) -> dict[str, int]:
        return {"item_id": item_id}

    client = TestClient(test_app, raise_server_exceptions=False)

    res = client.get("/missing", headers={"X-Request-ID": "req_custom_001"})
    assert res.status_code == 404
    assert res.headers["X-Request-ID"] == "req_custom_001"
    assert "X-Process-Time-Ms" in res.headers
    body = res.json()
    assert body["success"] is False
    assert body["error"]["error_code"] == "RESOURCE_NOT_FOUND"
    assert body["error"]["request_id"] == "req_custom_001"

    val_res = client.get("/validate/not-an-int")
    assert val_res.status_code == 422
    assert val_res.json()["error"]["error_code"] == "REQUEST_VALIDATION_ERROR"
