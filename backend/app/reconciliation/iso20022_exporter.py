"""Simulated ISO 20022 pain.001.001.03 & camt.053.001.02 XML clearing file exporters."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount

_PAIN001_NS = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"
_CAMT053_NS = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"


def _iso_amount_str(amount: Decimal, currency: Currency) -> str:
    """Format Decimal strictly to currency decimal precision (0dp JPY, 2dp others)."""
    q = quantize_amount(amount, currency)
    if currency == Currency.JPY:
        return str(q.quantize(Decimal("1")))
    return f"{q.quantize(Decimal('0.01')):.2f}"


@dataclass(frozen=True, slots=True)
class ISO20022PayoutInstruction:
    """Single credit transfer entry inside an ISO 20022 pain.001 batch."""

    end_to_end_id: str
    creditor_name: str
    creditor_iban: str
    creditor_bic: str
    currency: Currency
    amount: Decimal
    remittance_info: str = "Merchant settlement payout"


@dataclass(frozen=True, slots=True)
class ISO20022StatementEntry:
    """Single booked entry inside an ISO 20022 camt.053 bank statement."""

    entry_reference: str
    direction: str  # "CRDT" | "DBIT"
    amount: Decimal
    booking_date: date
    value_date: date
    counterparty_name: str
    narrative: str


class ISO20022Exporter:
    """Generates well-formed simulated ISO 20022 XML clearing & statement documents."""

    @staticmethod
    def build_pain001(
        *,
        debtor_name: str,
        debtor_iban: str,
        debtor_bic: str,
        instructions: list[ISO20022PayoutInstruction],
        message_id: str | None = None,
        requested_execution_date: date | None = None,
        created_at: datetime | None = None,
    ) -> tuple[str, Decimal]:
        """Build ISO 20022 pain.001.001.03 Credit Transfer XML & verified control sum."""
        if not instructions:
            raise ValidationError("ISO 20022 pain.001 export requires at least one instruction.")

        currencies = {inst.currency for inst in instructions}
        if len(currencies) != 1:
            raise ValidationError("Single pain.001 batch must use one uniform currency.")
        curr = next(iter(currencies))

        ctrl_sum = Decimal("0")
        for inst in instructions:
            amt = validate_positive_amount(inst.amount, currency=curr)
            ctrl_sum = quantize_amount(ctrl_sum + amt, curr)

        msg_id = message_id or generate_reference("p001")
        ts = (created_at or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
        exec_date = (requested_execution_date or date.today()).isoformat()

        doc = ET.Element("Document", xmlns=_PAIN001_NS)
        root = ET.SubElement(doc, "CstmrCdtTrfInitn")

        grp_hdr = ET.SubElement(root, "GrpHdr")
        ET.SubElement(grp_hdr, "MsgId").text = msg_id
        ET.SubElement(grp_hdr, "CreDtTm").text = ts
        ET.SubElement(grp_hdr, "NbOfTxs").text = str(len(instructions))
        ET.SubElement(grp_hdr, "CtrlSum").text = _iso_amount_str(ctrl_sum, curr)
        initg_pty = ET.SubElement(grp_hdr, "InitgPty")
        ET.SubElement(initg_pty, "Nm").text = debtor_name.strip()

        pmt_inf = ET.SubElement(root, "PmtInf")
        ET.SubElement(pmt_inf, "PmtInfId").text = f"{msg_id}-BATCH-1"
        ET.SubElement(pmt_inf, "PmtMtd").text = "TRF"
        ET.SubElement(pmt_inf, "NbOfTxs").text = str(len(instructions))
        ET.SubElement(pmt_inf, "CtrlSum").text = _iso_amount_str(ctrl_sum, curr)
        ET.SubElement(pmt_inf, "ReqdExctnDt").text = exec_date

        dbtr = ET.SubElement(pmt_inf, "Dbtr")
        ET.SubElement(dbtr, "Nm").text = debtor_name.strip()
        dbtr_acct = ET.SubElement(pmt_inf, "DbtrAcct")
        ET.SubElement(ET.SubElement(dbtr_acct, "Id"), "IBAN").text = debtor_iban.strip()
        dbtr_agt = ET.SubElement(pmt_inf, "DbtrAgt")
        ET.SubElement(ET.SubElement(dbtr_agt, "FinInstnId"), "BIC").text = debtor_bic.strip()

        for inst in instructions:
            tx = ET.SubElement(pmt_inf, "CdtTrfTxInf")
            pmt_id = ET.SubElement(tx, "PmtId")
            ET.SubElement(pmt_id, "EndToEndId").text = inst.end_to_end_id.strip()

            amt_el = ET.SubElement(tx, "Amt")
            instd = ET.SubElement(amt_el, "InstdAmt", Ccy=curr.value)
            instd.text = _iso_amount_str(inst.amount, curr)

            cdtr_agt = ET.SubElement(tx, "CdtrAgt")
            ET.SubElement(
                ET.SubElement(cdtr_agt, "FinInstnId"), "BIC"
            ).text = inst.creditor_bic.strip()

            cdtr = ET.SubElement(tx, "Cdtr")
            ET.SubElement(cdtr, "Nm").text = inst.creditor_name.strip()

            cdtr_acct = ET.SubElement(tx, "CdtrAcct")
            ET.SubElement(ET.SubElement(cdtr_acct, "Id"), "IBAN").text = inst.creditor_iban.strip()

            rmt = ET.SubElement(tx, "RmtInf")
            ET.SubElement(rmt, "Ustrd").text = inst.remittance_info.strip()[:140]

        xml_bytes = ET.tostring(doc, encoding="utf-8", xml_declaration=True)
        return xml_bytes.decode("utf-8"), ctrl_sum

    @staticmethod
    def build_camt053(
        *,
        account_iban: str,
        currency: Currency,
        opening_balance: Decimal,
        closing_balance: Decimal,
        entries: list[ISO20022StatementEntry],
        statement_id: str | None = None,
        created_at: datetime | None = None,
    ) -> tuple[str, bool]:
        """Build ISO 20022 camt.053.001.02 statement XML and verify opening/closing parity."""
        stmt_id = statement_id or generate_reference("c053")
        ts_now = created_at or datetime.now(UTC)
        ts_iso = ts_now.strftime("%Y-%m-%dT%H:%M:%SZ")

        open_q = quantize_amount(opening_balance, currency)
        close_q = quantize_amount(closing_balance, currency)
        credits = Decimal("0")
        debits = Decimal("0")

        for ent in entries:
            amt = validate_positive_amount(ent.amount, currency=currency)
            if ent.direction == "CRDT":
                credits = quantize_amount(credits + amt, currency)
            elif ent.direction == "DBIT":
                debits = quantize_amount(debits + amt, currency)
            else:
                raise ValidationError(f"Unsupported camt.053 direction '{ent.direction}'.")

        computed_close = quantize_amount(open_q + credits - debits, currency)
        balance_ok = computed_close == close_q

        doc = ET.Element("Document", xmlns=_CAMT053_NS)
        root = ET.SubElement(doc, "BkToCstmrStmt")

        grp_hdr = ET.SubElement(root, "GrpHdr")
        ET.SubElement(grp_hdr, "MsgId").text = stmt_id
        ET.SubElement(grp_hdr, "CreDtTm").text = ts_iso

        stmt = ET.SubElement(root, "Stmt")
        ET.SubElement(stmt, "Id").text = stmt_id
        ET.SubElement(stmt, "CreDtTm").text = ts_iso
        acct = ET.SubElement(stmt, "Acct")
        ET.SubElement(ET.SubElement(acct, "Id"), "IBAN").text = account_iban.strip()
        ET.SubElement(acct, "Ccy").text = currency.value

        for code, bal in (("OPBD", open_q), ("CLBD", close_q)):
            bal_el = ET.SubElement(stmt, "Bal")
            cd_or_prtry = ET.SubElement(ET.SubElement(bal_el, "Tp"), "CdOrPrtry")
            ET.SubElement(cd_or_prtry, "Cd").text = code
            amt_el = ET.SubElement(bal_el, "Amt", Ccy=currency.value)
            amt_el.text = _iso_amount_str(abs(bal), currency)
            ET.SubElement(bal_el, "CdtDbtInd").text = "CRDT" if bal >= Decimal("0") else "DBIT"
            dt_el = ET.SubElement(bal_el, "Dt")
            ET.SubElement(dt_el, "Dt").text = ts_now.date().isoformat()

        for ent in entries:
            ntry = ET.SubElement(stmt, "Ntry")
            ET.SubElement(ntry, "NtryRef").text = ent.entry_reference.strip()
            amt_el = ET.SubElement(ntry, "Amt", Ccy=currency.value)
            amt_el.text = _iso_amount_str(ent.amount, currency)
            ET.SubElement(ntry, "CdtDbtInd").text = ent.direction
            ET.SubElement(ntry, "Sts").text = "BOOK"
            ET.SubElement(ET.SubElement(ntry, "BookgDt"), "Dt").text = ent.booking_date.isoformat()
            ET.SubElement(ET.SubElement(ntry, "ValDt"), "Dt").text = ent.value_date.isoformat()
            ET.SubElement(ntry, "AddtlNtryInf").text = (
                f"{ent.counterparty_name.strip()}: {ent.narrative.strip()}"[:500]
            )

        xml_bytes = ET.tostring(doc, encoding="utf-8", xml_declaration=True)
        return xml_bytes.decode("utf-8"), balance_ok
