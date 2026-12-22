"""CSV and ReportLab PDF export builders for PayFlow financial analytics reports."""

import csv
import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.schemas.analytics import (
    DailyPaymentReportResponse,
    ExecutiveReportSnapshot,
    MerchantPerformanceReportResponse,
)
from app.transactions.exporter import sanitize_csv_cell


class ReportExporter:
    """Generates regulatory-grade CSV spreadsheets and formatted ReportLab PDFs."""

    @staticmethod
    def daily_report_to_csv(report: DailyPaymentReportResponse) -> str:
        """Render DailyPaymentReportResponse rows as formula-safe CSV."""
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "report_date",
                "total_payments",
                "successful_payments",
                "failed_payments",
                "gross_volume",
                "fee_revenue",
                "net_volume",
                "refund_count",
                "refund_volume",
                "success_rate_percent",
            ]
        )
        for day in report.days:
            writer.writerow(
                [
                    sanitize_csv_cell(day.report_date.isoformat()),
                    sanitize_csv_cell(day.total_payments),
                    sanitize_csv_cell(day.successful_payments),
                    sanitize_csv_cell(day.failed_payments),
                    sanitize_csv_cell(day.gross_volume),
                    sanitize_csv_cell(day.fee_revenue),
                    sanitize_csv_cell(day.net_volume),
                    sanitize_csv_cell(day.refund_count),
                    sanitize_csv_cell(day.refund_volume),
                    sanitize_csv_cell(day.success_rate_percent),
                ]
            )
        return buf.getvalue()

    @staticmethod
    def merchant_performance_to_csv(report: MerchantPerformanceReportResponse) -> str:
        """Render MerchantPerformanceReportResponse rows as formula-safe CSV."""
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "merchant_code",
                "business_name",
                "status",
                "total_payments",
                "successful_payments",
                "failed_payments",
                "success_rate_percent",
                "gross_volume",
                "fee_volume",
                "net_volume",
                "refund_count",
                "refund_volume",
                "refund_rate_percent",
            ]
        )
        for row in report.merchants:
            writer.writerow(
                [
                    sanitize_csv_cell(row.merchant_code),
                    sanitize_csv_cell(row.business_name),
                    sanitize_csv_cell(row.status),
                    sanitize_csv_cell(row.total_payments),
                    sanitize_csv_cell(row.successful_payments),
                    sanitize_csv_cell(row.failed_payments),
                    sanitize_csv_cell(row.success_rate_percent),
                    sanitize_csv_cell(row.gross_volume),
                    sanitize_csv_cell(row.fee_volume),
                    sanitize_csv_cell(row.net_volume),
                    sanitize_csv_cell(row.refund_count),
                    sanitize_csv_cell(row.refund_volume),
                    sanitize_csv_cell(row.refund_rate_percent),
                ]
            )
        return buf.getvalue()

    @staticmethod
    def executive_summary_to_pdf(snapshot: ExecutiveReportSnapshot) -> bytes:
        """Render ExecutiveReportSnapshot into a clean multi-section ReportLab PDF."""
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter, title="PayFlow Executive Financial Report")
        styles = getSampleStyleSheet()
        story = [
            Paragraph("PayFlow Enterprise — Executive Financial Report", styles["Title"]),
            Paragraph(
                (
                    f"Period: {snapshot.date_from.isoformat()} to {snapshot.date_to.isoformat()} | "
                    f"Generated: {snapshot.generated_at.strftime('%Y-%m-%d %H:%M UTC')}"
                ),
                styles["Normal"],
            ),
            Spacer(1, 14),
            Paragraph("Summary Metrics", styles["Heading2"]),
        ]

        summary_table = Table(
            [
                ["Metric", "Value"],
                ["Total Payments", str(snapshot.daily_report.total_payments)],
                ["Gross Payment Volume", f"${snapshot.daily_report.total_gross_volume}"],
                ["Platform Fee Revenue", f"${snapshot.daily_report.total_fee_revenue}"],
                ["Average Approval Rate", f"{snapshot.daily_report.average_success_rate_percent}%"],
                ["Completed Refunds", str(snapshot.refund_analytics.completed_refunds)],
                ["Total Refund Amount", f"${snapshot.refund_analytics.total_refund_amount}"],
                [
                    "Refund-to-Gross Ratio",
                    f"{snapshot.refund_analytics.refund_to_gross_ratio_percent}%",
                ],
            ],
            colWidths=[240, 200],
        )
        summary_table.setStyle(ReportExporter._default_table_style())
        story.extend(
            [
                summary_table,
                Spacer(1, 16),
                Paragraph("Payment Method Breakdown", styles["Heading2"]),
            ]
        )

        method_rows = [["Method", "Attempts", "Succeeded", "Approval Rate", "Captured Volume"]]
        for m in snapshot.success_rate.by_method:
            method_rows.append(
                [
                    m.payment_method,
                    str(m.total_attempts),
                    str(m.successful_attempts),
                    f"{m.success_rate_percent}%",
                    f"${m.captured_volume}",
                ]
            )
        if len(method_rows) == 1:
            method_rows.append(["No attempts in period", "0", "0", "0.00%", "$0.00"])

        method_table = Table(method_rows, colWidths=[130, 75, 75, 95, 110])
        method_table.setStyle(ReportExporter._default_table_style())
        story.extend(
            [
                method_table,
                Spacer(1, 16),
                Paragraph("Daily Breakdown", styles["Heading2"]),
            ]
        )

        daily_rows = [["Date", "Payments", "Succeeded", "Gross", "Fees", "Refunds"]]
        for d in snapshot.daily_report.days[-15:]:
            daily_rows.append(
                [
                    d.report_date.isoformat(),
                    str(d.total_payments),
                    str(d.successful_payments),
                    f"${d.gross_volume}",
                    f"${d.fee_revenue}",
                    f"${d.refund_volume}",
                ]
            )
        daily_table = Table(daily_rows, colWidths=[90, 75, 75, 85, 80, 80])
        daily_table.setStyle(ReportExporter._default_table_style())
        story.append(daily_table)

        doc.build(story)
        return buf.getvalue()

    @staticmethod
    def merchant_performance_to_pdf(
        report: MerchantPerformanceReportResponse,
        *,
        generated_at: datetime,
    ) -> bytes:
        """Render MerchantPerformanceReportResponse to a tabular ReportLab PDF."""
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter, title="PayFlow Merchant Performance Report")
        styles = getSampleStyleSheet()
        story = [
            Paragraph("PayFlow Enterprise — Merchant Performance Report", styles["Title"]),
            Paragraph(
                f"Total Merchants: {report.total_merchants} | "
                f"Gross Volume: ${report.total_gross_volume} | "
                f"Generated: {generated_at.strftime('%Y-%m-%d %H:%M UTC')}",
                styles["Normal"],
            ),
            Spacer(1, 14),
        ]
        rows = [["Code", "Business Name", "Status", "Payments", "Success %", "Gross Volume"]]
        for m in report.merchants[:30]:
            rows.append(
                [
                    m.merchant_code,
                    m.business_name[:28],
                    m.status,
                    str(m.total_payments),
                    f"{m.success_rate_percent}%",
                    f"${m.gross_volume}",
                ]
            )
        if len(rows) == 1:
            rows.append(["-", "No merchants found", "-", "0", "0.00%", "$0.00"])
        tbl = Table(rows, colWidths=[110, 145, 85, 65, 65, 85])
        tbl.setStyle(ReportExporter._default_table_style())
        story.append(tbl)
        doc.build(story)
        return buf.getvalue()

    @staticmethod
    def _default_table_style() -> TableStyle:
        return TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F172A")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
