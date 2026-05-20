"""PDFExporter — renders the heatmap HTML + summary table to PDF via xhtml2pdf."""

import logging
import textwrap
from pathlib import Path
from typing import Optional

from sfmc_heatmap.models.email_send import EmailSend
from sfmc_heatmap.models.url_stats import URLStats

logger = logging.getLogger(__name__)


class PDFExporter:
    """Produces a PDF that contains:

    1. A **cover page** with send-level summary metrics.
    2. The **heatmap-annotated email** rendered as HTML.
    3. A **tabulated URL click data** table.

    WeasyPrint is used for HTML→PDF conversion. If it is not installed the
    class raises ``PDFExportError`` with a helpful message.
    """

    def __init__(
        self,
        heatmap_html: str,
        url_stats: list[URLStats],
        email_send: EmailSend,
    ) -> None:
        self._heatmap_html = heatmap_html
        self._stats = url_stats
        self._send = email_send

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def export(self, filepath: str) -> str:
        """Render and write the PDF to *filepath*, returning the resolved path."""
        try:
            from xhtml2pdf import pisa
        except ImportError:
            raise PDFExportError(
                "xhtml2pdf is required for PDF export. "
                "Install it with: pip install xhtml2pdf"
            )

        path = Path(filepath)
        path.parent.mkdir(parents=True, exist_ok=True)

        full_html = self._build_pdf_document()

        logger.info("Rendering PDF via xhtml2pdf …")
        with open(str(path), "wb") as pdf_file:
            status = pisa.CreatePDF(full_html.encode("utf-8"), dest=pdf_file)

        if status.err:
            raise PDFExportError(f"xhtml2pdf error (code {status.err})")

        logger.info("PDF export saved to %s", path)
        return str(path)

    # ------------------------------------------------------------------
    # Private: document assembly
    # ------------------------------------------------------------------

    def _build_pdf_document(self) -> str:
        return textwrap.dedent(f"""\
            <!DOCTYPE html>
            <html>
            <head>
                <meta charset="UTF-8">
                <style>
                    {self._page_css()}
                </style>
            </head>
            <body>
                {self._cover_section()}
                <div class="page-break"></div>
                {self._heatmap_section()}
                <div class="page-break"></div>
                {self._stats_table_section()}
            </body>
            </html>
        """)

    # ------------------------------------------------------------------
    # Private: sections
    # ------------------------------------------------------------------

    def _cover_section(self) -> str:
        s = self._send
        rows = [
            ("Email Name", s.email_name),
            ("Subject", s.subject),
            ("Send Date", s.send_date_display),
            ("From", f"{s.from_name} &lt;{s.from_address}&gt;"),
            ("Job ID", s.job_id),
            ("Status", s.status),
        ]
        metric_rows = [
            ("Total Sent", f"{s.sent_count:,}"),
            ("Total Delivered", f"{s.delivered_count:,}"),
            ("Unique Opens", f"{s.unique_opens:,}"),
            ("Open Rate", f"{s.open_rate}%"),
            ("Unique Clicks", f"{s.unique_clicks:,}"),
            ("Click Rate (CTOR)", f"{s.click_rate}%"),
            ("URLs Tracked", str(len(self._stats))),
            ("Total Clicks", f"{sum(x.total_clicks for x in self._stats):,}"),
        ]
        info_html = "".join(
            f"<tr><th>{label}</th><td>{val}</td></tr>" for label, val in rows
        )
        metric_html = "".join(
            f"<tr><th>{label}</th><td>{val}</td></tr>" for label, val in metric_rows
        )
        return textwrap.dedent(f"""\
            <section class="cover">
                <h1>Email Click Heatmap Report</h1>
                <h2>{s.email_name or "—"}</h2>
                <table class="cover-table">
                    {info_html}
                </table>
                <h3 style="margin-top:24px;">Send Metrics</h3>
                <table class="cover-table">
                    {metric_html}
                </table>
            </section>
        """)

    def _heatmap_section(self) -> str:
        return textwrap.dedent(f"""\
            <section class="heatmap-section">
                <h2>Heatmap View</h2>
                <p class="subtitle">Links are outlined by heat level. Hover badges show total clicks.</p>
                <div class="email-frame">
                    {self._heatmap_html}
                </div>
            </section>
        """)

    def _stats_table_section(self) -> str:
        rows_html = ""
        for i, stat in enumerate(self._stats, start=1):
            cta = stat.link_text or "—"
            rows_html += textwrap.dedent(f"""\
                <tr style="background-color:{stat.heat_level.background_rgba};">
                    <td class="tc">{i}</td>
                    <td class="cta-cell">{cta}</td>
                    <td class="url-cell" title="{stat.url}">{stat.display_url}</td>
                    <td>{stat.alias or "—"}</td>
                    <td class="tc">{stat.total_clicks:,}</td>
                    <td class="tc">{stat.unique_clicks:,}</td>
                    <td class="tc">{stat.click_share_pct}%</td>
                    <td class="tc">{stat.ctor_pct}%</td>
                    <td class="tc" style="color:{stat.heat_level.hex_color};font-weight:bold;">
                        {stat.heat_level.label}
                    </td>
                </tr>
            """)

        return textwrap.dedent(f"""\
            <section class="stats-section">
                <h2>URL Click Data</h2>
                <table class="stats-table">
                    <thead>
                        <tr>
                            <th>#</th>
                            <th>CTA / Link Text</th>
                            <th>URL</th>
                            <th>Alias</th>
                            <th>Total Clicks</th>
                            <th>Unique Clicks</th>
                            <th>Click Share</th>
                            <th>CTOR</th>
                            <th>Heat Level</th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows_html}
                    </tbody>
                </table>
            </section>
        """)

    # ------------------------------------------------------------------
    # Private: CSS
    # ------------------------------------------------------------------

    @staticmethod
    def _page_css() -> str:
        return textwrap.dedent("""\
            @page { size: A4; margin: 15mm; }

            body {
                font-family: Arial, sans-serif;
                font-size: 11px;
                color: #212121;
                margin: 0;
            }
            h1 { font-size: 22px; color: #212121; margin: 0 0 6px 0; }
            h2 { font-size: 16px; color: #444; border-bottom: 2px solid #212121;
                 padding-bottom: 4px; margin: 0 0 12px 0; }
            h3 { font-size: 13px; color: #444; margin: 0 0 6px 0; }
            .subtitle { color: #666; font-size: 11px; margin: -8px 0 12px 0; }
            .page-break { page-break-after: always; }
            section { margin-bottom: 20px; }

            /* Cover */
            .cover h1 { border-bottom: 3px solid #B71C1C; padding-bottom: 8px; }
            .cover-table { width: 100%; border-collapse: collapse; font-size: 11px; }
            .cover-table th {
                width: 35%; text-align: right; padding: 4px 10px 4px 0;
                font-weight: bold; color: #555;
            }
            .cover-table td { padding: 4px 0; color: #212121; }

            /* Email frame */
            .email-frame {
                border: 1px solid #ccc;
                padding: 0;
                overflow: hidden;
                transform-origin: top left;
                width: 100%;
            }
            .email-frame img { max-width: 100%; height: auto; }

            /* Stats table */
            .stats-table {
                width: 100%;
                border-collapse: collapse;
                font-size: 10px;
            }
            .stats-table thead tr {
                background: #212121;
                color: #fff;
            }
            .stats-table th, .stats-table td {
                padding: 4px 6px;
                border: 1px solid #e0e0e0;
                vertical-align: middle;
            }
            .stats-table .tc { text-align: center; }
            .stats-table .cta-cell {
                max-width: 120px;
                font-size: 9px;
                font-weight: 500;
            }
            .stats-table .url-cell {
                max-width: 160px;
                word-break: break-all;
                font-size: 9px;
            }
        """)


class PDFExportError(Exception):
    """Raised when PDF export fails."""
