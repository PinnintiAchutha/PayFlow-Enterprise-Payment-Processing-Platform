"""Simulated BAI2 & SWIFT MT940 bank statement parsers for treasury reconciliation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.money import quantize_amount, to_decimal

_BAI2_CREDIT_TYPES = frozenset({"108", "115", "142", "165", "175", "195", "275"})
_BAI2_DEBIT_TYPES = frozenset({"409", "451", "469", "475", "495", "575", "699"})
_MT940_BAL_RE = re.compile(r"^([CD])(\d{6})([A-Z]{3})([0-9,]+)$")
_MT940_TX_RE = re.compile(r"^(\d{6})(\d{4})?([CD]|RC|RD)([0-9,]+)([A-Z0-9]{4})(.+)?$")


@dataclass(frozen=True, slots=True)
class StatementTransaction:
    """Normalized bank statement line extracted from BAI2 or SWIFT MT940 feeds."""

    line_number: int
    value_date: date
    direction: str  # "credit" | "debit"
    type_code: str
    amount: Decimal
    bank_reference: str
    customer_reference: str
    narrative: str


@dataclass(frozen=True, slots=True)
class ParsedBankStatement:
    """Parsed bank statement summary including balance continuity verification."""

    format_name: str
    statement_reference: str
    account_identifier: str
    currency: Currency
    as_of_date: date
    opening_balance: Decimal
    closing_balance: Decimal
    total_credits: Decimal
    total_debits: Decimal
    computed_closing_balance: Decimal
    balance_checksum_valid: bool
    transactions: list[StatementTransaction] = field(default_factory=list)


def _parse_bai2_implied_amount(raw: str, currency: Currency) -> Decimal:
    cleaned = raw.strip().rstrip("/")
    if not cleaned:
        raise ValidationError("BAI2 amount token cannot be empty.")
    if "." in cleaned:
        return quantize_amount(to_decimal(cleaned), currency)
    if not cleaned.lstrip("-").isdigit():
        raise ValidationError(f"Invalid BAI2 numeric token '{cleaned}'.")
    cents = Decimal(cleaned)
    divisor = Decimal("1") if currency == Currency.JPY else Decimal("100")
    return quantize_amount(cents / divisor, currency)


def _parse_bai2_date(yymmdd: str) -> date:
    if len(yymmdd) != 6 or not yymmdd.isdigit():
        raise ValidationError(f"Invalid BAI2 YYMMDD date '{yymmdd}'.")
    year = 2000 + int(yymmdd[0:2])
    month = int(yymmdd[2:4])
    day = int(yymmdd[4:6])
    return date(year, month, day)


def _parse_mt940_decimal(raw: str, currency: Currency) -> Decimal:
    normalized = raw.strip().replace(",", ".")
    return quantize_amount(to_decimal(normalized), currency)


class BankStatementParser:
    """Unified offline parser for simulated BAI2 and SWIFT MT940 settlement statements."""

    @staticmethod
    def parse_bai2(raw_text: str) -> ParsedBankStatement:
        """Parse BAI2 flat-file statement verifying 01/02/03/16/88/49 record continuity."""
        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        if not lines:
            raise ValidationError("BAI2 statement payload is empty.")

        account_id = ""
        currency = Currency.USD
        as_of = date.today()
        stmt_ref = "BAI2-STMT"
        opening_bal: Decimal | None = None
        closing_bal: Decimal | None = None
        txs: list[StatementTransaction] = []

        for idx, line in enumerate(lines, start=1):
            stripped = line.rstrip("/")
            parts = [p.strip() for p in stripped.split(",")]
            rec_code = parts[0]

            if rec_code == "01":
                if len(parts) < 5:
                    raise ValidationError(f"Line {idx}: malformed BAI2 01 header.")
                as_of = _parse_bai2_date(parts[3])
                stmt_ref = f"BAI2-{parts[1]}-{parts[3]}"
            elif rec_code == "02":
                if len(parts) >= 5 and parts[4]:
                    as_of = _parse_bai2_date(parts[4])
            elif rec_code == "03":
                if len(parts) < 6:
                    raise ValidationError(f"Line {idx}: malformed BAI2 03 account record.")
                account_id = parts[1]
                currency = Currency(parts[2].upper())
                # Type codes in pairs (type_code, amount) starting at index 3
                pos = 3
                while pos + 1 < len(parts):
                    t_code = parts[pos]
                    if t_code == "010" and parts[pos + 1]:
                        opening_bal = _parse_bai2_implied_amount(parts[pos + 1], currency)
                        pos += 2
                    elif t_code == "015" and parts[pos + 1]:
                        closing_bal = _parse_bai2_implied_amount(parts[pos + 1], currency)
                        pos += 2
                    else:
                        pos += 1
            elif rec_code == "16":
                if len(parts) < 3:
                    raise ValidationError(f"Line {idx}: malformed BAI2 16 detail record.")
                t_code = parts[1]
                amt = _parse_bai2_implied_amount(parts[2], currency)
                if amt <= Decimal("0"):
                    raise ValidationError(f"Line {idx}: BAI2 transaction amount must be > 0.")
                if t_code in _BAI2_CREDIT_TYPES:
                    direction = "credit"
                elif t_code in _BAI2_DEBIT_TYPES:
                    direction = "debit"
                else:
                    direction = "credit" if int(t_code) < 400 else "debit"
                bank_ref = parts[4] if len(parts) > 4 else ""
                cust_ref = parts[5] if len(parts) > 5 else ""
                narrative = ",".join(parts[6:]) if len(parts) > 6 else ""
                txs.append(
                    StatementTransaction(
                        line_number=idx,
                        value_date=as_of,
                        direction=direction,
                        type_code=t_code,
                        amount=amt,
                        bank_reference=bank_ref,
                        customer_reference=cust_ref,
                        narrative=narrative.strip(),
                    )
                )
            elif rec_code == "88" and txs:
                last = txs[-1]
                extra_note = ",".join(parts[1:]).strip()
                merged_note = f"{last.narrative} {extra_note}".strip()
                txs[-1] = StatementTransaction(
                    line_number=last.line_number,
                    value_date=last.value_date,
                    direction=last.direction,
                    type_code=last.type_code,
                    amount=last.amount,
                    bank_reference=last.bank_reference,
                    customer_reference=last.customer_reference,
                    narrative=merged_note,
                )

        if not account_id or opening_bal is None or closing_bal is None:
            raise ValidationError(
                "BAI2 statement must include 03 account record with 010 opening and 015 closing."
            )

        credits = quantize_amount(
            sum((t.amount for t in txs if t.direction == "credit"), Decimal("0")), currency
        )
        debits = quantize_amount(
            sum((t.amount for t in txs if t.direction == "debit"), Decimal("0")), currency
        )
        computed = quantize_amount(opening_bal + credits - debits, currency)

        return ParsedBankStatement(
            format_name="BAI2",
            statement_reference=stmt_ref,
            account_identifier=account_id,
            currency=currency,
            as_of_date=as_of,
            opening_balance=opening_bal,
            closing_balance=closing_bal,
            total_credits=credits,
            total_debits=debits,
            computed_closing_balance=computed,
            balance_checksum_valid=(computed == closing_bal),
            transactions=txs,
        )

    @staticmethod
    def parse_mt940(raw_text: str) -> ParsedBankStatement:
        """Parse SWIFT MT940 statement (:20:, :25:, :60F:, :61:, :86:, :62F:)."""
        lines = [line.rstrip() for line in raw_text.splitlines() if line.strip()]
        if not lines:
            raise ValidationError("MT940 statement payload is empty.")

        stmt_ref = ""
        account_id = ""
        currency = Currency.USD
        as_of = date.today()
        opening_bal: Decimal | None = None
        closing_bal: Decimal | None = None
        txs: list[StatementTransaction] = []

        for idx, line in enumerate(lines, start=1):
            if line.startswith(":20:"):
                stmt_ref = line[4:].strip()
            elif line.startswith(":25:"):
                account_id = line[4:].strip()
            elif line.startswith((":60F:", ":60M:")):
                m = _MT940_BAL_RE.match(line[5:].strip())
                if not m:
                    raise ValidationError(f"Line {idx}: invalid MT940 :60F: opening balance.")
                sign, yymmdd, curr_code, amt_str = m.groups()
                currency = Currency(curr_code)
                as_of = _parse_bai2_date(yymmdd)
                val = _parse_mt940_decimal(amt_str, currency)
                opening_bal = -val if sign == "D" else val
            elif line.startswith((":62F:", ":62M:")):
                m = _MT940_BAL_RE.match(line[5:].strip())
                if not m:
                    raise ValidationError(f"Line {idx}: invalid MT940 :62F: closing balance.")
                sign, yymmdd, curr_code, amt_str = m.groups()
                currency = Currency(curr_code)
                as_of = _parse_bai2_date(yymmdd)
                val = _parse_mt940_decimal(amt_str, currency)
                closing_bal = -val if sign == "D" else val
            elif line.startswith(":61:"):
                m = _MT940_TX_RE.match(line[4:].strip())
                if not m:
                    raise ValidationError(f"Line {idx}: invalid MT940 :61: transaction line.")
                val_yymmdd, _, dc_mark, amt_str, tx_type, rest = m.groups()
                tx_date = _parse_bai2_date(val_yymmdd)
                amt = _parse_mt940_decimal(amt_str, currency)
                direction = "credit" if dc_mark in {"C", "RD"} else "debit"
                refs = (rest or "").strip().split("//", maxsplit=1)
                cust_ref = refs[0].strip()
                bank_ref = refs[1].strip() if len(refs) > 1 else ""
                txs.append(
                    StatementTransaction(
                        line_number=idx,
                        value_date=tx_date,
                        direction=direction,
                        type_code=tx_type,
                        amount=amt,
                        bank_reference=bank_ref,
                        customer_reference=cust_ref,
                        narrative="",
                    )
                )
            elif line.startswith(":86:") and txs:
                last = txs[-1]
                note = line[4:].strip()
                merged = f"{last.narrative} {note}".strip()
                txs[-1] = StatementTransaction(
                    line_number=last.line_number,
                    value_date=last.value_date,
                    direction=last.direction,
                    type_code=last.type_code,
                    amount=last.amount,
                    bank_reference=last.bank_reference,
                    customer_reference=last.customer_reference,
                    narrative=merged,
                )

        if not account_id or opening_bal is None or closing_bal is None:
            raise ValidationError("MT940 statement missing :25:, :60F:, or :62F: records.")

        credits = quantize_amount(
            sum((t.amount for t in txs if t.direction == "credit"), Decimal("0")), currency
        )
        debits = quantize_amount(
            sum((t.amount for t in txs if t.direction == "debit"), Decimal("0")), currency
        )
        computed = quantize_amount(opening_bal + credits - debits, currency)
        return ParsedBankStatement(
            format_name="MT940",
            statement_reference=stmt_ref or "MT940-STMT",
            account_identifier=account_id,
            currency=currency,
            as_of_date=as_of,
            opening_balance=opening_bal,
            closing_balance=closing_bal,
            total_credits=credits,
            total_debits=debits,
            computed_closing_balance=computed,
            balance_checksum_valid=(computed == closing_bal),
            transactions=txs,
        )
