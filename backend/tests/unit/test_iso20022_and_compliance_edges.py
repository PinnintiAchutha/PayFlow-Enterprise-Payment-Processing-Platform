"""Unit tests for ISO 20022 XML exporters and compliance invariant edge boundaries."""

import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.reconciliation.iso20022_exporter import (
    ISO20022Exporter,
    ISO20022PayoutInstruction,
    ISO20022StatementEntry,
)

PAIN_NS = "{urn:iso:std:iso:20022:tech:xsd:pain.001.001.03}"
CAMT_NS = "{urn:iso:std:iso:20022:tech:xsd:camt.053.001.02}"


def test_iso20022_pain001_usd_and_jpy_xml_structure_and_escaping() -> None:
    """Validate ISO 20022 pain.001.001.03 XML structure, control sums, and XML escaping."""
    instructions = [
        ISO20022PayoutInstruction(
            end_to_end_id="E2E-STL-001",
            creditor_name="Acme & Sons <Retail> Ltd",
            creditor_iban="DE89370400440532013000",
            creditor_bic="COBADEFFXXX",
            currency=Currency.USD,
            amount=Decimal("1250.50"),
            remittance_info="Weekly payout #12 & reserve release",
        ),
        ISO20022PayoutInstruction(
            end_to_end_id="E2E-STL-002",
            creditor_name="Global SaaS Inc",
            creditor_iban="GB29NWBK60161331926819",
            creditor_bic="NWBKGB2LXXX",
            currency=Currency.USD,
            amount=Decimal("749.50"),
        ),
    ]
    xml_str, ctrl_sum = ISO20022Exporter.build_pain001(
        debtor_name="PayFlow Treasury US",
        debtor_iban="US64SVBKUS6S3300958879",
        debtor_bic="SVBKUS6SXXX",
        instructions=instructions,
        message_id="MSG-2026-001",
        requested_execution_date=date(2026, 12, 23),
        created_at=datetime(2026, 12, 22, 9, 30, tzinfo=UTC),
    )
    assert ctrl_sum == Decimal("2000.0000")
    root = ET.fromstring(xml_str)
    ctrl_node = root.find(f".//{PAIN_NS}GrpHdr/{PAIN_NS}CtrlSum")
    tx_count_node = root.find(f".//{PAIN_NS}GrpHdr/{PAIN_NS}NbOfTxs")
    assert ctrl_node is not None and ctrl_node.text == "2000.00"
    assert tx_count_node is not None and tx_count_node.text == "2"

    # XML entity escaping preserves special characters cleanly on parse
    cdtr_names = [el.text for el in root.findall(f".//{PAIN_NS}Cdtr/{PAIN_NS}Nm")]
    assert "Acme & Sons <Retail> Ltd" in cdtr_names

    # Zero-decimal JPY formatting check
    jpy_xml, jpy_sum = ISO20022Exporter.build_pain001(
        debtor_name="PayFlow JP",
        debtor_iban="JP120009000000000001",
        debtor_bic="BOTKJPJTXXX",
        instructions=[
            ISO20022PayoutInstruction(
                end_to_end_id="JPY-1",
                creditor_name="Tokyo Electronics",
                creditor_iban="JP990001000000000002",
                creditor_bic="MHCBJPJTXXX",
                currency=Currency.JPY,
                amount=Decimal("15000"),
            )
        ],
    )
    assert jpy_sum == Decimal("15000")
    jpy_root = ET.fromstring(jpy_xml)
    instd = jpy_root.find(f".//{PAIN_NS}InstdAmt")
    assert instd is not None and instd.text == "15000" and instd.attrib["Ccy"] == "JPY"


def test_iso20022_pain001_rejects_empty_mixed_currency_and_non_positive() -> None:
    """Enforce single currency, positive amounts, and non-empty batch instructions."""
    with pytest.raises(ValidationError):
        ISO20022Exporter.build_pain001(
            debtor_name="D",
            debtor_iban="US1",
            debtor_bic="BIC1",
            instructions=[],
        )

    with pytest.raises(ValidationError):
        ISO20022Exporter.build_pain001(
            debtor_name="D",
            debtor_iban="US1",
            debtor_bic="BIC1",
            instructions=[
                ISO20022PayoutInstruction("1", "A", "I1", "B1", Currency.USD, Decimal("10.00")),
                ISO20022PayoutInstruction("2", "B", "I2", "B2", Currency.EUR, Decimal("10.00")),
            ],
        )

    with pytest.raises(ValidationError):
        ISO20022Exporter.build_pain001(
            debtor_name="D",
            debtor_iban="US1",
            debtor_bic="BIC1",
            instructions=[
                ISO20022PayoutInstruction("1", "A", "I1", "B1", Currency.USD, Decimal("0.00")),
            ],
        )


def test_iso20022_camt053_statement_xml_and_balance_parity() -> None:
    """Validate ISO 20022 camt.053.001.02 statement XML and parity flag detection."""
    entries = [
        ISO20022StatementEntry(
            entry_reference="ENT-CR-1",
            direction="CRDT",
            amount=Decimal("600.00"),
            booking_date=date(2026, 12, 22),
            value_date=date(2026, 12, 22),
            counterparty_name="Acquirer Settlement",
            narrative="Card clearing batch",
        ),
        ISO20022StatementEntry(
            entry_reference="ENT-DB-1",
            direction="DBIT",
            amount=Decimal("100.00"),
            booking_date=date(2026, 12, 22),
            value_date=date(2026, 12, 22),
            counterparty_name="Fee Sweep",
            narrative="Interchange assessment",
        ),
    ]
    xml_ok, parity_ok = ISO20022Exporter.build_camt053(
        account_iban="DE89370400440532013000",
        currency=Currency.EUR,
        opening_balance=Decimal("1000.00"),
        closing_balance=Decimal("1500.00"),
        entries=entries,
        statement_id="STMT-2026-12-22",
    )
    assert parity_ok is True
    root = ET.fromstring(xml_ok)
    ntries = root.findall(f".//{CAMT_NS}Ntry")
    assert len(ntries) == 2

    _, parity_bad = ISO20022Exporter.build_camt053(
        account_iban="DE89370400440532013000",
        currency=Currency.EUR,
        opening_balance=Decimal("1000.00"),
        closing_balance=Decimal("1999.00"),
        entries=entries,
    )
    assert parity_bad is False

    with pytest.raises(ValidationError):
        ISO20022Exporter.build_camt053(
            account_iban="DE89370400440532013000",
            currency=Currency.EUR,
            opening_balance=Decimal("100.00"),
            closing_balance=Decimal("100.00"),
            entries=[
                ISO20022StatementEntry(
                    "E1", "BAD_DIR", Decimal("10.00"), date.today(), date.today(), "X", "Y"
                )
            ],
        )
