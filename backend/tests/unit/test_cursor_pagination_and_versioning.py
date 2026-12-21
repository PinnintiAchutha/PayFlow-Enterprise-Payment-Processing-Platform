"""Unit tests for HMAC cursor pagination, sparse fieldsets, and API versioning headers."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.exceptions import ValidationError
from app.core.pagination import CursorPaginator, select_sparse_fields
from app.middleware.versioning import (
    APIVersioningMiddleware,
    APIVersionRegistry,
    APIVersionSpec,
)


def test_cursor_paginator_round_trip_and_tamper_rejection() -> None:
    paginator = CursorPaginator("payflow-cursor-secret-key")
    ts = datetime(2026, 6, 1, 12, 30, tzinfo=UTC)
    token = paginator.encode(sort_value=ts, record_id="pay_99", direction="next")

    decoded = paginator.decode(token)
    assert decoded.record_id == "pay_99"
    assert decoded.sort_value == ts.isoformat()
    assert decoded.direction == "next"

    # Flip one character in signature -> must reject
    payload_part, sig_part = token.rsplit(".", 1)
    bad_sig = ("A" if sig_part[0] != "A" else "B") + sig_part[1:]
    with pytest.raises(ValidationError, match="signature"):
        paginator.decode(f"{payload_part}.{bad_sig}")

    # Keyset page walk without gaps or duplicates
    dataset = [
        {"id": f"rec_{i:02d}", "created_at": ts + timedelta(minutes=i), "amount": Decimal("10.00")}
        for i in range(7)
    ]
    page1 = paginator.build_page(dataset[:4], limit=3)
    assert [r["id"] for r in page1.items] == ["rec_00", "rec_01", "rec_02"]
    assert page1.has_more is True
    assert page1.next_cursor is not None

    page2 = paginator.build_page(dataset[3:], limit=3)
    assert [r["id"] for r in page2.items] == ["rec_03", "rec_04", "rec_05"]
    assert page2.has_more is True

    page3 = paginator.build_page(dataset[6:], limit=3)
    assert [r["id"] for r in page3.items] == ["rec_06"]
    assert page3.has_more is False
    assert page3.next_cursor is None


def test_sparse_field_projection_and_versioning_middleware() -> None:
    rows = [
        {"id": "t_1", "amount": "25.00", "currency": "USD", "internal_notes": "secret"},
        {"id": "t_2", "amount": "50.00", "currency": "EUR", "internal_notes": "hidden"},
    ]
    projected = select_sparse_fields(
        rows,
        "id, amount",
        allowed_fields={"id", "amount", "currency"},
    )
    assert projected == [
        {"id": "t_1", "amount": "25.00"},
        {"id": "t_2", "amount": "50.00"},
    ]

    with pytest.raises(ValidationError, match="not permitted"):
        select_sparse_fields(rows, ["id", "internal_notes"], allowed_fields={"id", "amount"})

    registry = APIVersionRegistry()
    registry.register(
        APIVersionSpec(
            version="v0",
            status="deprecated",
            sunset_http_date="Wed, 30 Dec 2026 23:59:59 GMT",
            successor_path="/api/v1",
        )
    )
    app = FastAPI()
    app.add_middleware(APIVersioningMiddleware, registry=registry)

    @app.get("/api/v1/ping")
    def ping_v1() -> dict[str, str]:
        return {"ok": "v1"}

    @app.get("/api/v0/ping")
    def ping_v0() -> dict[str, str]:
        return {"ok": "v0"}

    tc = TestClient(app)
    r1 = tc.get("/api/v1/ping")
    assert r1.headers["X-PayFlow-API-Version"] == "v1"
    assert r1.headers["X-PayFlow-API-Status"] == "active"
    assert "Deprecation" not in r1.headers

    r0 = tc.get("/api/v0/ping")
    assert r0.headers["X-PayFlow-API-Version"] == "v0"
    assert r0.headers["X-PayFlow-API-Status"] == "deprecated"
    assert r0.headers["Deprecation"] == "true"
    assert r0.headers["Sunset"] == "Wed, 30 Dec 2026 23:59:59 GMT"
    assert 'rel="successor-version"' in r0.headers["Link"]
