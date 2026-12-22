"""Safe CSV and JSON transaction export builders."""

import csv
import io
import json
from collections.abc import Iterable

from app.schemas.transactions import TransactionResponse

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: object) -> str:
    """Neutralize spreadsheet formula injection in exported CSV cells."""
    text = "" if value is None else str(value)
    if text.startswith(_FORMULA_PREFIXES):
        return f"'{text}"
    return text


_sanitize_csv_cell = sanitize_csv_cell


class TransactionExporter:
    """Formats TransactionResponse collections into downloadable CSV or JSON."""

    CSV_HEADERS = [
        "transaction_reference",
        "payment_id",
        "merchant_id",
        "customer_user_id",
        "transaction_type",
        "status",
        "amount",
        "fee_amount",
        "net_amount",
        "currency",
        "reconciliation_status",
        "settled",
        "gateway_reference",
        "notes",
        "created_at",
    ]

    @classmethod
    def to_csv(cls, items: Iterable[TransactionResponse]) -> str:
        """Render transactions as RFC-4180 CSV with formula-injection protection."""
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(cls.CSV_HEADERS)
        for tx in items:
            writer.writerow(
                [
                    _sanitize_csv_cell(tx.transaction_reference),
                    _sanitize_csv_cell(tx.payment_id),
                    _sanitize_csv_cell(tx.merchant_id),
                    _sanitize_csv_cell(tx.customer_user_id),
                    _sanitize_csv_cell(tx.transaction_type),
                    _sanitize_csv_cell(tx.status),
                    _sanitize_csv_cell(tx.amount),
                    _sanitize_csv_cell(tx.fee_amount),
                    _sanitize_csv_cell(tx.net_amount),
                    _sanitize_csv_cell(tx.currency),
                    _sanitize_csv_cell(tx.reconciliation_status),
                    _sanitize_csv_cell(tx.settled),
                    _sanitize_csv_cell(tx.gateway_reference),
                    _sanitize_csv_cell(tx.notes),
                    _sanitize_csv_cell(tx.created_at.isoformat()),
                ]
            )
        return buf.getvalue()

    @classmethod
    def to_json(cls, items: Iterable[TransactionResponse]) -> str:
        """Render transactions as a formatted JSON export payload."""
        rows = [item.model_dump(mode="json") for item in items]
        return json.dumps({"count": len(rows), "transactions": rows}, indent=2)
