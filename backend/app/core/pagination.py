"""HMAC-signed keyset cursor pagination, offset metadata helpers, and sparse fieldset selection."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel

from app.core.exceptions import ValidationError


@dataclass(frozen=True, slots=True)
class CursorPayload:
    """Decoded keyset cursor identifying the boundary record."""

    sort_value: str
    record_id: str
    direction: Literal["next", "prev"] = "next"


@dataclass(frozen=True, slots=True)
class CursorPage[T]:
    """Paginated slice returned from keyset cursor evaluation."""

    items: list[T]
    next_cursor: str | None
    has_more: bool
    limit: int


def _serialize_cursor_value(value: Any) -> str:
    """Convert heterogeneous sort key values into deterministic strings."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


class CursorPaginator:
    """Create and verify HMAC-signed opaque keyset pagination cursors."""

    def __init__(self, signing_secret: str) -> None:
        if not signing_secret or len(signing_secret) < 8:
            raise ValidationError("Cursor signing secret must be at least 8 characters.")
        self._secret = signing_secret.encode("utf-8")

    def _sign(self, payload_b64: str) -> str:
        digest = hmac.new(self._secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    def encode(
        self,
        *,
        sort_value: Any,
        record_id: str,
        direction: Literal["next", "prev"] = "next",
    ) -> str:
        """Encode and sign a cursor token safe for URL query parameters."""
        raw = json.dumps(
            {
                "v": _serialize_cursor_value(sort_value),
                "id": record_id,
                "dir": direction,
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        payload_b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        signature = self._sign(payload_b64)
        return f"{payload_b64}.{signature}"

    def decode(self, token: str) -> CursorPayload:
        """Verify HMAC signature and unpack a cursor token."""
        if not token or "." not in token:
            raise ValidationError("Malformed pagination cursor.")
        payload_b64, sig = token.rsplit(".", 1)
        expected_sig = self._sign(payload_b64)
        if not hmac.compare_digest(sig, expected_sig):
            raise ValidationError("Invalid or tampered pagination cursor signature.")

        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        try:
            decoded = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        except Exception as exc:
            raise ValidationError("Corrupted pagination cursor payload.") from exc

        direction = decoded.get("dir", "next")
        if direction not in ("next", "prev"):
            raise ValidationError("Invalid pagination cursor direction.")
        record_id = decoded.get("id")
        if not isinstance(record_id, str) or not record_id:
            raise ValidationError("Pagination cursor missing record identifier.")
        return CursorPayload(
            sort_value=str(decoded.get("v", "")),
            record_id=record_id,
            direction=direction,
        )

    def build_page[T](
        self,
        fetched_items: Sequence[T],
        *,
        limit: int,
        sort_attr: str = "created_at",
        id_attr: str = "id",
    ) -> CursorPage[T]:
        """Slice ``limit + 1`` query results into a bounded page with next cursor."""
        if limit < 1:
            raise ValidationError("Page limit must be at least 1.")
        has_more = len(fetched_items) > limit
        items = list(fetched_items[:limit])
        next_cursor: str | None = None
        if has_more and items:
            tail = items[-1]
            sort_val = tail[sort_attr] if isinstance(tail, dict) else getattr(tail, sort_attr)
            rec_id = tail[id_attr] if isinstance(tail, dict) else getattr(tail, id_attr)
            next_cursor = self.encode(sort_value=sort_val, record_id=str(rec_id), direction="next")
        return CursorPage(items=items, next_cursor=next_cursor, has_more=has_more, limit=limit)


def select_sparse_fields(
    records: Iterable[BaseModel | dict[str, Any]],
    fields: Sequence[str] | str | None,
    *,
    allowed_fields: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Project records onto requested field names while enforcing optional allowlists."""
    if fields is None:
        selected: list[str] | None = None
    elif isinstance(fields, str):
        selected = [part.strip() for part in fields.split(",") if part.strip()]
    else:
        selected = [f.strip() for f in fields if f.strip()]

    if selected is not None and allowed_fields is not None:
        disallowed = sorted(set(selected) - allowed_fields)
        if disallowed:
            raise ValidationError(
                "Requested fields are not permitted for projection.",
                details={"disallowed_fields": disallowed},
            )

    projected: list[dict[str, Any]] = []
    for rec in records:
        data = rec.model_dump() if isinstance(rec, BaseModel) else dict(rec)
        if selected is None:
            projected.append(data)
        else:
            projected.append({field: data[field] for field in selected if field in data})
    return projected
