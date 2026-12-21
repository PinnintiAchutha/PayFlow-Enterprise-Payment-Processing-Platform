"""Parsers for simulated external gateway CSV and JSON settlement clearing files."""

import csv
import io
import json
from dataclasses import dataclass, field
from decimal import Decimal

from app.core.constants import Currency, TransactionStatus
from app.core.exceptions import ValidationError
from app.core.money import quantize_amount, to_decimal
from app.reconciliation.engine import GatewaySnapshot


@dataclass(frozen=True, slots=True)
class ParsedGatewayFeed:
    """Normalized records parsed from an external clearing file plus summary metadata."""

    source_format: str
    snapshots: list[GatewaySnapshot] = field(default_factory=list)
    total_gateway_volume: Decimal = Decimal("0.00")
    duplicate_references: list[str] = field(default_factory=list)


class GatewayFileParser:
    """Validates and parses simulated CSV or JSON gateway settlement files."""

    REQUIRED_COLUMNS = frozenset({"payment_reference", "gateway_amount", "gateway_status"})

    @classmethod
    def parse_csv(
        cls,
        raw_csv: str,
        *,
        currency: Currency = Currency.USD,
        expected_total: Decimal | None = None,
    ) -> ParsedGatewayFeed:
        """Parse RFC-4180 CSV gateway report validating columns, amounts, and duplicates."""
        if not raw_csv or not raw_csv.strip():
            raise ValidationError("Gateway CSV feed cannot be empty.")

        reader = csv.DictReader(io.StringIO(raw_csv.strip()))
        fieldnames = {name.strip() for name in (reader.fieldnames or [])}
        missing = cls.REQUIRED_COLUMNS - fieldnames
        if missing:
            raise ValidationError(
                "Gateway CSV missing required columns.",
                details={"missing_columns": sorted(missing)},
            )

        snapshots: list[GatewaySnapshot] = []
        seen_refs: set[str] = set()
        duplicates: list[str] = []
        running_total = Decimal("0")

        for row_idx, row in enumerate(reader, start=1):
            ref = (row.get("payment_reference") or "").strip()
            raw_amt = (row.get("gateway_amount") or "").strip()
            status = (row.get("gateway_status") or TransactionStatus.COMPLETED.value).strip()
            if not ref:
                raise ValidationError(f"Row {row_idx} has blank payment_reference.")
            amt = quantize_amount(to_decimal(raw_amt), currency)
            if amt <= Decimal("0"):
                raise ValidationError(f"Row {row_idx} has non-positive gateway_amount.")

            if ref in seen_refs:
                duplicates.append(ref)
            seen_refs.add(ref)
            running_total += amt
            snapshots.append(
                GatewaySnapshot(
                    payment_reference=ref,
                    gateway_amount=amt,
                    gateway_status=status,
                )
            )

        norm_total = quantize_amount(running_total, currency)
        if expected_total is not None and norm_total != quantize_amount(expected_total, currency):
            raise ValidationError(
                "Gateway CSV control total mismatch.",
                details={"expected": str(expected_total), "actual": str(norm_total)},
            )

        return ParsedGatewayFeed(
            source_format="csv",
            snapshots=snapshots,
            total_gateway_volume=norm_total,
            duplicate_references=duplicates,
        )

    @classmethod
    def parse_json(
        cls,
        raw_json: str,
        *,
        currency: Currency = Currency.USD,
        expected_total: Decimal | None = None,
    ) -> ParsedGatewayFeed:
        """Parse simulated JSON clearing batch payload into GatewaySnapshot list."""
        try:
            payload = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"Malformed gateway JSON feed: {exc}") from exc

        records = payload.get("records") if isinstance(payload, dict) else payload
        if not isinstance(records, list):
            raise ValidationError("Gateway JSON feed must contain a list of records.")

        snapshots: list[GatewaySnapshot] = []
        seen_refs: set[str] = set()
        duplicates: list[str] = []
        running_total = Decimal("0")

        for idx, item in enumerate(records, start=1):
            if not isinstance(item, dict):
                raise ValidationError(f"Record index {idx} must be a JSON object.")
            ref = str(item.get("payment_reference") or "").strip()
            if not ref:
                raise ValidationError(f"Record index {idx} missing payment_reference.")
            amt = quantize_amount(to_decimal(item.get("gateway_amount", "")), currency)
            if amt <= Decimal("0"):
                raise ValidationError(f"Record index {idx} has non-positive gateway_amount.")
            status = str(item.get("gateway_status") or TransactionStatus.COMPLETED.value).strip()

            if ref in seen_refs:
                duplicates.append(ref)
            seen_refs.add(ref)
            running_total += amt
            snapshots.append(
                GatewaySnapshot(
                    payment_reference=ref,
                    gateway_amount=amt,
                    gateway_status=status,
                )
            )

        norm_total = quantize_amount(running_total, currency)
        if expected_total is not None and norm_total != quantize_amount(expected_total, currency):
            raise ValidationError(
                "Gateway JSON control total mismatch.",
                details={"expected": str(expected_total), "actual": str(norm_total)},
            )

        return ParsedGatewayFeed(
            source_format="json",
            snapshots=snapshots,
            total_gateway_volume=norm_total,
            duplicate_references=duplicates,
        )
