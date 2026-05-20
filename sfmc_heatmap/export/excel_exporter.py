"""ExcelExporter — produces a multi-sheet .xlsx with click heatmap data."""

import logging
from pathlib import Path
from typing import Optional

import openpyxl
from openpyxl.styles import (
    Font, PatternFill, Alignment, Border, Side, numbers
)
from openpyxl.utils import get_column_letter
from openpyxl.chart import BarChart, Reference

from sfmc_heatmap.models.email_send import EmailSend
from sfmc_heatmap.models.url_stats import URLStats, HeatLevel

logger = logging.getLogger(__name__)

# Hex fills for each heat level (openpyxl takes ARGB without "#")
_HEAT_FILLS: dict[HeatLevel, str] = {
    HeatLevel.NONE: "FFE0E0E0",
    HeatLevel.LOW: "FFC8E6C9",
    HeatLevel.MEDIUM: "FFFFF9C4",
    HeatLevel.HIGH: "FFFFE0B2",
    HeatLevel.VERY_HIGH: "FFFFCDD2",
}

_HEADER_FILL = PatternFill("solid", fgColor="FF212121")
_HEADER_FONT = Font(bold=True, color="FFFFFFFF", name="Calibri", size=11)
_THIN_BORDER = Border(
    left=Side(style="thin", color="FFE0E0E0"),
    right=Side(style="thin", color="FFE0E0E0"),
    top=Side(style="thin", color="FFE0E0E0"),
    bottom=Side(style="thin", color="FFE0E0E0"),
)


class ExcelExporter:
    """Generates a formatted Excel workbook with:

    - **Summary** sheet: high-level send metrics.
    - **URL Click Data** sheet: per-URL stats with heatmap row colouring.
    - **Chart** sheet: bar chart of top-20 URLs by total clicks.
    """

    def __init__(self, email_send: EmailSend, url_stats: list[URLStats]) -> None:
        self._send = email_send
        self._stats = url_stats

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def export(self, filepath: str) -> str:
        """Write the workbook to *filepath* and return the resolved path."""
        path = Path(filepath)
        path.parent.mkdir(parents=True, exist_ok=True)

        wb = openpyxl.Workbook()
        wb.remove(wb.active)  # remove default empty sheet

        self._create_summary_sheet(wb)
        self._create_clicks_sheet(wb)
        if self._stats:
            self._create_chart_sheet(wb)

        wb.save(str(path))
        logger.info("Excel export saved to %s", path)
        return str(path)

    # ------------------------------------------------------------------
    # Sheet builders
    # ------------------------------------------------------------------

    def _create_summary_sheet(self, wb: openpyxl.Workbook) -> None:
        ws = wb.create_sheet("Summary")
        ws.sheet_view.showGridLines = False

        # Title
        ws.merge_cells("A1:D1")
        title_cell = ws["A1"]
        title_cell.value = "SFMC Email Click Heatmap — Summary"
        title_cell.font = Font(bold=True, size=14, name="Calibri")
        title_cell.alignment = Alignment(horizontal="left")
        ws.row_dimensions[1].height = 28

        rows = [
            ("Email Name", self._send.email_name),
            ("Subject", self._send.subject),
            ("Send Date", self._send.send_date_display),
            ("From", f"{self._send.from_name} <{self._send.from_address}>"),
            ("Job ID", self._send.job_id),
            ("Status", self._send.status),
            ("", ""),
            ("Total Sent", self._send.sent_count),
            ("Total Delivered", self._send.delivered_count),
            ("Unique Opens", self._send.unique_opens),
            ("Open Rate", f"{self._send.open_rate}%"),
            ("Unique Clicks", self._send.unique_clicks),
            ("Click Rate (CTOR)", f"{self._send.click_rate}%"),
            ("", ""),
            ("Total URLs Tracked", len(self._stats)),
            ("Total Clicks (all URLs)", sum(s.total_clicks for s in self._stats)),
        ]

        for i, (label, value) in enumerate(rows, start=3):
            label_cell = ws.cell(row=i, column=1, value=label)
            value_cell = ws.cell(row=i, column=2, value=value)
            if label:
                label_cell.font = Font(bold=True, name="Calibri", size=11)
                label_cell.alignment = Alignment(horizontal="right")
                value_cell.alignment = Alignment(horizontal="left")
                label_cell.border = _THIN_BORDER
                value_cell.border = _THIN_BORDER

        ws.column_dimensions["A"].width = 28
        ws.column_dimensions["B"].width = 50

    def _create_clicks_sheet(self, wb: openpyxl.Workbook) -> None:
        ws = wb.create_sheet("URL Click Data")
        ws.sheet_view.showGridLines = False

        headers = [
            "#", "CTA / Link Text", "URL", "Alias",
            "Total Clicks", "Unique Clicks", "Click Share %", "CTOR %", "Heat Level",
        ]
        col_widths = [5, 30, 60, 20, 14, 14, 15, 10, 14]

        for col_idx, (header, width) in enumerate(zip(headers, col_widths), start=1):
            cell = ws.cell(row=1, column=col_idx, value=header)
            cell.fill = _HEADER_FILL
            cell.font = _HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = _THIN_BORDER
            ws.column_dimensions[get_column_letter(col_idx)].width = width

        ws.row_dimensions[1].height = 22
        ws.freeze_panes = "A2"

        for row_idx, stat in enumerate(self._stats, start=2):
            fill = PatternFill("solid", fgColor=_HEAT_FILLS[stat.heat_level])
            row_data = [
                row_idx - 1,
                stat.link_text or "",
                stat.url,
                stat.alias,
                stat.total_clicks,
                stat.unique_clicks,
                stat.click_share_pct,
                stat.ctor_pct,
                stat.heat_level.label,
            ]
            # Columns with left-aligned text (1-based): CTA=2, URL=3, Alias=4
            text_cols = {2, 3, 4}
            for col_idx, value in enumerate(row_data, start=1):
                cell = ws.cell(row=row_idx, column=col_idx, value=value)
                cell.fill = fill
                cell.border = _THIN_BORDER
                cell.alignment = Alignment(
                    horizontal="left" if col_idx in text_cols else "center",
                    vertical="center",
                    wrap_text=(col_idx in text_cols),
                )
                if col_idx in (5, 6):
                    cell.number_format = "#,##0"
                if col_idx in (7, 8):
                    cell.number_format = "0.00%"

            ws.row_dimensions[row_idx].height = 20

        # Auto-filter
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}1"

    def _create_chart_sheet(self, wb: openpyxl.Workbook) -> None:
        ws = wb.create_sheet("Click Chart")
        ws.sheet_view.showGridLines = False

        # Write compact data for the chart (top 20 by total clicks)
        top = self._stats[:20]
        ws["A1"] = "URL (truncated)"
        ws["B1"] = "Total Clicks"
        ws["C1"] = "Unique Clicks"
        for header_cell in [ws["A1"], ws["B1"], ws["C1"]]:
            header_cell.fill = _HEADER_FILL
            header_cell.font = _HEADER_FONT

        for i, stat in enumerate(top, start=2):
            ws.cell(row=i, column=1, value=stat.display_url)
            ws.cell(row=i, column=2, value=stat.total_clicks)
            ws.cell(row=i, column=3, value=stat.unique_clicks)

        ws.column_dimensions["A"].width = 50

        # Bar chart
        chart = BarChart()
        chart.type = "col"
        chart.title = f"Top {len(top)} URLs by Clicks — {self._send.email_name}"
        chart.y_axis.title = "Clicks"
        chart.x_axis.title = "URL"
        chart.style = 10
        chart.width = 30
        chart.height = 18

        data_ref = Reference(ws, min_col=2, max_col=3, min_row=1, max_row=1 + len(top))
        cats_ref = Reference(ws, min_col=1, min_row=2, max_row=1 + len(top))
        chart.add_data(data_ref, titles_from_data=True)
        chart.set_categories(cats_ref)

        ws.add_chart(chart, "E2")
