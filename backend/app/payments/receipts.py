"""Itemized customer payment receipts, tax breakdowns, and refund credit note PDFs."""

import io
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, to_decimal


@dataclass(frozen=True, slots=True)
class ReceiptLineItem:
    """Single itemized product/service line on a customer payment receipt or credit note."""

    description: str
    quantity: int
    unit_price: Decimal
    tax_amount: Decimal
    line_total: Decimal


@dataclass(frozen=True, slots=True)
class CustomerReceiptDocument:
    """Structured customer receipt or refund credit note supporting JSON & PDF export."""

    receipt_number: str
    document_type: str  # payment_receipt or refund_credit_note
    payment_reference: str
    merchant_name: str
    customer_email_masked: str
    currency: Currency
    subtotal_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal
    issued_at: datetime
    items: list[ReceiptLineItem] = field(default_factory=list)
    notes: str | None = None


class CustomerReceiptGenerator:
    """Builds Decimal-verified payment receipts and ReportLab PDF receipt documents."""

    @staticmethod
    def build_receipt(
        *,
        payment_reference: str,
        merchant_name: str,
        customer_email_masked: str,
        currency: Currency,
        line_inputs: list[tuple[str, int, Decimal, Decimal]],  # (desc, qty, unit_price, tax)
        document_type: str = "payment_receipt",
        notes: str | None = None,
        issued_at: datetime | None = None,
    ) -> CustomerReceiptDocument:
        """Assemble an itemized receipt verifying exact line-item arithmetic parity."""
        if not line_inputs:
            raise ValidationError("Receipt requires at least one line item.")
        if document_type not in {"payment_receipt", "refund_credit_note"}:
            raise ValidationError(
                "document_type must be 'payment_receipt' or 'refund_credit_note'."
            )

        items: list[ReceiptLineItem] = []
        subtotal = Decimal("0")
        tax_sum = Decimal("0")

        for desc, qty, unit_price, line_tax in line_inputs:
            if not desc.strip() or qty < 1:
                raise ValidationError("Each receipt item needs a description and quantity >= 1.")
            q_unit = quantize_amount(to_decimal(unit_price), currency)
            q_tax = quantize_amount(to_decimal(line_tax), currency)
            if q_unit <= Decimal("0") or q_tax < Decimal("0"):
                raise ValidationError("Line item price must be positive and tax non-negative.")

            net_line = quantize_amount(q_unit * Decimal(qty), currency)
            gross_line = quantize_amount(net_line + q_tax, currency)
            subtotal = quantize_amount(subtotal + net_line, currency)
            tax_sum = quantize_amount(tax_sum + q_tax, currency)

            items.append(
                ReceiptLineItem(
                    description=desc.strip(),
                    quantity=qty,
                    unit_price=q_unit,
                    tax_amount=q_tax,
                    line_total=gross_line,
                )
            )

        total = quantize_amount(subtotal + tax_sum, currency)
        prefix = "rcp" if document_type == "payment_receipt" else "crd"
        return CustomerReceiptDocument(
            receipt_number=generate_reference(prefix),
            document_type=document_type,
            payment_reference=payment_reference,
            merchant_name=merchant_name.strip(),
            customer_email_masked=customer_email_masked,
            currency=currency,
            subtotal_amount=subtotal,
            tax_amount=tax_sum,
            total_amount=total,
            issued_at=issued_at or datetime.now(UTC),
            items=items,
            notes=notes,
        )

    @staticmethod
    def render_pdf(doc: CustomerReceiptDocument) -> bytes:
        """Render a customer receipt or credit note into a clean ReportLab PDF binary."""
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=letter)
        title = (
            "PAYFLOW PAYMENT RECEIPT"
            if doc.document_type == "payment_receipt"
            else "PAYFLOW REFUND CREDIT NOTE"
        )
        y = 750
        c.setFont("Helvetica-Bold", 14)
        c.drawString(50, y, title)
        y -= 24

        c.setFont("Helvetica", 10)
        c.drawString(50, y, f"Receipt #: {doc.receipt_number}")
        c.drawString(320, y, f"Issued: {doc.issued_at.strftime('%Y-%m-%d %H:%M UTC')}")
        y -= 16
        c.drawString(50, y, f"Merchant: {doc.merchant_name}")
        c.drawString(320, y, f"Payment Ref: {doc.payment_reference}")
        y -= 16
        c.drawString(50, y, f"Customer: {doc.customer_email_masked}")
        y -= 26

        c.setFont("Helvetica-Bold", 10)
        c.drawString(50, y, "Item")
        c.drawString(290, y, "Qty")
        c.drawString(340, y, "Unit")
        c.drawString(420, y, "Tax")
        c.drawString(490, y, "Total")
        y -= 14
        c.line(50, y, 560, y)
        y -= 16

        c.setFont("Helvetica", 9)
        for item in doc.items:
            c.drawString(50, y, item.description[:42])
            c.drawString(290, y, str(item.quantity))
            c.drawString(340, y, f"{item.unit_price} {doc.currency.value}")
            c.drawString(420, y, f"{item.tax_amount}")
            c.drawString(490, y, f"{item.line_total}")
            y -= 16

        y -= 10
        c.line(340, y, 560, y)
        y -= 18
        c.setFont("Helvetica-Bold", 10)
        c.drawString(340, y, "Subtotal:")
        c.drawString(470, y, f"{doc.subtotal_amount} {doc.currency.value}")
        y -= 16
        c.drawString(340, y, "Tax:")
        c.drawString(470, y, f"{doc.tax_amount} {doc.currency.value}")
        y -= 16
        c.drawString(340, y, "Total:")
        c.drawString(470, y, f"{doc.total_amount} {doc.currency.value}")

        c.showPage()
        c.save()
        return buf.getvalue()
