"""Simulated NACHA ACH and SEPA XML pain.001 clearing manifest builders for offline testing."""

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.masking import mask_account_reference
from app.core.money import quantize_amount, to_decimal


@dataclass(frozen=True, slots=True)
class ClearingPayoutInstruction:
    """Normalized simulated merchant settlement disbursement entry."""

    settlement_reference: str
    merchant_code: str
    beneficiary_name: str
    masked_account_tail4: str
    amount: Decimal
    currency: Currency


@dataclass(frozen=True, slots=True)
class ClearingFileManifest:
    """Generated simulated clearing batch artifact with control totals and checksum."""

    manifest_reference: str
    rail_format: str  # sim_nacha_ach or sim_sepa_pain001
    entry_count: int
    total_minor_units: int
    total_amount: Decimal
    currency: Currency
    content: str
    generated_at: datetime
    included_references: list[str] = field(default_factory=list)


class SimulatedClearingFileGenerator:
    """Formats simulated merchant payouts into verifiable NACHA ACH or SEPA XML manifests."""

    @staticmethod
    def _validate_instructions(
        instructions: list[ClearingPayoutInstruction],
        *,
        expected_currency: Currency,
    ) -> Decimal:
        if not instructions:
            raise ValidationError("Clearing batch requires at least one payout instruction.")

        running = Decimal("0")
        for item in instructions:
            if item.currency != expected_currency:
                raise ValidationError(
                    f"Currency mismatch in clearing batch: expected {expected_currency.value}, "
                    f"got {item.currency.value}."
                )
            amt = quantize_amount(to_decimal(item.amount), expected_currency)
            if amt <= Decimal("0"):
                raise ValidationError("Clearing instruction amount must be positive.")
            running = quantize_amount(running + amt, expected_currency)
        return running

    @classmethod
    def build_simulated_ach_batch(
        cls,
        instructions: list[ClearingPayoutInstruction],
        *,
        origin_label: str = "PAYFLOW_SIM_TREASURY",
        now: datetime | None = None,
    ) -> ClearingFileManifest:
        """Render fixed-header simulated NACHA-style clearing batch (USD)."""
        total_amt = cls._validate_instructions(instructions, expected_currency=Currency.USD)
        ts = now or datetime.now(UTC)
        manifest_ref = generate_reference("ach")
        total_cents = int(total_amt * Decimal("100"))

        lines = [
            f"101 000000000 000000000{ts.strftime('%y%m%d%H%M')}A094101{origin_label:<23}",
            f"5220{origin_label:<16}{'MERCHPAYOUT':<10}{ts.strftime('%y%m%d')}0001",
        ]
        refs: list[str] = []
        for idx, item in enumerate(instructions, start=1):
            cents = int(quantize_amount(item.amount, Currency.USD) * Decimal("100"))
            safe_acct = mask_account_reference(item.masked_account_tail4, visible_tail=4)
            lines.append(
                f"622{idx:06d}{safe_acct:<8}{cents:010d}"
                f"{item.settlement_reference[:22]:<22}{item.beneficiary_name[:22]:<22}"
            )
            refs.append(item.settlement_reference)

        lines.append(f"8220{len(instructions):06d}{total_cents:012d}{0:012d}{manifest_ref}")
        lines.append(f"9000001{len(lines) + 1:06d}{len(instructions):08d}{total_cents:012d}")

        return ClearingFileManifest(
            manifest_reference=manifest_ref,
            rail_format="sim_nacha_ach",
            entry_count=len(instructions),
            total_minor_units=total_cents,
            total_amount=total_amt,
            currency=Currency.USD,
            content="\n".join(lines),
            generated_at=ts,
            included_references=refs,
        )

    @classmethod
    def build_simulated_sepa_xml(
        cls,
        instructions: list[ClearingPayoutInstruction],
        *,
        initiating_party: str = "PayFlow Simulated Clearing",
        now: datetime | None = None,
    ) -> ClearingFileManifest:
        """Render valid XML ISO-20022-inspired simulated SEPA pain.001 clearing manifest (EUR)."""
        total_amt = cls._validate_instructions(instructions, expected_currency=Currency.EUR)
        ts = now or datetime.now(UTC)
        manifest_ref = generate_reference("sep")
        total_cents = int(total_amt * Decimal("100"))

        root = ET.Element("Document", attrib={"schema": "payflow-sim-pain.001.001.09"})
        cstmr = ET.SubElement(root, "CstmrCdtTrfInitn")
        grp = ET.SubElement(cstmr, "GrpHdr")
        ET.SubElement(grp, "MsgId").text = manifest_ref
        ET.SubElement(grp, "CreDtTm").text = ts.isoformat()
        ET.SubElement(grp, "NbOfTxs").text = str(len(instructions))
        ET.SubElement(grp, "CtrlSum").text = format(total_amt, "f")
        initg = ET.SubElement(grp, "InitgPty")
        ET.SubElement(initg, "Nm").text = initiating_party

        pmt_inf = ET.SubElement(cstmr, "PmtInf")
        refs: list[str] = []
        for item in instructions:
            tx_el = ET.SubElement(pmt_inf, "CdtTrfTxInf")
            ET.SubElement(tx_el, "EndToEndId").text = item.settlement_reference
            ET.SubElement(tx_el, "InstdAmt", attrib={"Ccy": "EUR"}).text = format(
                quantize_amount(item.amount, Currency.EUR), "f"
            )
            ET.SubElement(tx_el, "CdtrNm").text = item.beneficiary_name
            ET.SubElement(tx_el, "CdtrAcctMasked").text = mask_account_reference(
                item.masked_account_tail4, visible_tail=4
            )
            refs.append(item.settlement_reference)

        xml_str = ET.tostring(root, encoding="unicode")
        return ClearingFileManifest(
            manifest_reference=manifest_ref,
            rail_format="sim_sepa_pain001",
            entry_count=len(instructions),
            total_minor_units=total_cents,
            total_amount=total_amt,
            currency=Currency.EUR,
            content=xml_str,
            generated_at=ts,
            included_references=refs,
        )
