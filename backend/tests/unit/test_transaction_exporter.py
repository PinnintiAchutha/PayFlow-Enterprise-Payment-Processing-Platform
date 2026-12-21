"""Unit tests for TransactionExporter CSV/JSON export and formula neutralization."""

import csv
import io
import json
from datetime import UTC, datetime
from decimal import Decimal

from app.schemas.transactions import TransactionResponse
from app.transactions.exporter import TransactionExporter


def test_transaction_exporter_csv_and_formula_neutralization() -> None:
    """CSV export preserves decimal precision and escapes formula prefixes."""
    row = TransactionResponse(
        id="tx-1",
        transaction_reference="txn_20261221_ABC123",
        payment_id="pay-1",
        merchant_id="mrc-1",
        customer_user_id="usr-1",
        transaction_type="payment",
        status="completed",
        amount=Decimal("125.5000"),
        fee_amount=Decimal("3.4400"),
        net_amount=Decimal("122.0600"),
        currency="USD",
        gateway_reference="gw_1",
        reconciliation_status="pending",
        settled=False,
        notes="=cmd|' /C calc'!A0",
        created_at=datetime(2026, 12, 21, 10, 0, tzinfo=UTC),
    )

    csv_text = TransactionExporter.to_csv([row])
    parsed = list(csv.reader(io.StringIO(csv_text)))
    assert parsed[0] == TransactionExporter.CSV_HEADERS
    assert parsed[1][0] == "txn_20261221_ABC123"
    assert parsed[1][6] == "125.5000"
    assert parsed[1][13].startswith("'=")

    json_text = TransactionExporter.to_json([row])
    doc = json.loads(json_text)
    assert doc["count"] == 1
    assert doc["transactions"][0]["net_amount"] == "122.0600"
