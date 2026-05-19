"""HeatmapService — top-level orchestrator that wires all components together."""

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from config import Config
from sfmc_heatmap.auth import SFMCAuthenticator
from sfmc_heatmap.api import SFMCRestClient, SFMCSoapClient, EmailStudioAPI, TrackingAPI
from sfmc_heatmap.heatmap import HeatmapGenerator
from sfmc_heatmap.export import ExcelExporter, PDFExporter
from sfmc_heatmap.models import EmailSend, URLStats
from sfmc_heatmap.utils.http import make_session

logger = logging.getLogger(__name__)

_CACHE_TTL = 300  # seconds — heatmap results cached per job_id


@dataclass
class HeatmapResult:
    """Holds all data produced for one email send's heatmap."""

    email_send: EmailSend
    url_stats: list[URLStats]
    heatmap_html: str


class HeatmapService:
    """Orchestrates authentication, data fetching, heatmap generation, and export.

    Instantiate once per application lifecycle; the authenticator caches tokens.
    """

    def __init__(self, config: type[Config] = Config) -> None:
        errors = config.validate()
        if errors:
            raise ConfigurationError(
                f"Missing required configuration: {', '.join(errors)}. "
                "Please set the corresponding environment variables."
            )

        self._config = config
        self._auth = SFMCAuthenticator(
            client_id=config.CLIENT_ID,
            client_secret=config.CLIENT_SECRET,
            auth_base_url=config.auth_base_url(),
            account_id=config.ACCOUNT_ID or None,
        )
        self._rest = SFMCRestClient(self._auth, config.rest_base_url())
        self._soap = SFMCSoapClient(self._auth, config.soap_base_url())
        self._email_api = EmailStudioAPI(self._soap, self._rest)
        self._tracking_api = TrackingAPI(self._rest, self._soap)

        self._heatmap_cache: dict[str, HeatmapResult] = {}
        self._heatmap_cache_ts: dict[str, float] = {}

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def list_emails(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 200,
    ) -> list[EmailSend]:
        """Return sent emails matching the optional date range."""
        logger.info("Fetching sent emails from SFMC…")
        return self._email_api.get_sent_emails(
            start_date=start_date, end_date=end_date, limit=limit
        )

    def generate_heatmap(self, job_id: str) -> HeatmapResult:
        """Fetch click data and produce a HeatmapResult for *job_id*.

        Results are cached for _CACHE_TTL seconds to avoid re-fetching on every
        page hit (the iframe view would otherwise trigger duplicate SOAP calls).
        """
        now = time.time()
        cached = self._heatmap_cache.get(job_id)
        if cached and (now - self._heatmap_cache_ts.get(job_id, 0)) < _CACHE_TTL:
            logger.debug("Returning cached heatmap for Job ID %s", job_id)
            return cached

        result = self._build_heatmap(job_id)
        self._heatmap_cache[job_id] = result
        self._heatmap_cache_ts[job_id] = now
        return result

    def export_excel(self, result: HeatmapResult, filename: Optional[str] = None) -> str:
        """Export *result* to an Excel file and return the file path."""
        fname = filename or f"heatmap_{result.email_send.job_id}.xlsx"
        fpath = str(Path(self._config.EXPORT_DIR) / fname)
        return ExcelExporter(result.email_send, result.url_stats).export(fpath)

    def export_pdf(self, result: HeatmapResult, filename: Optional[str] = None) -> str:
        """Export *result* to a PDF file and return the file path."""
        fname = filename or f"heatmap_{result.email_send.job_id}.pdf"
        fpath = str(Path(self._config.EXPORT_DIR) / fname)
        return PDFExporter(result.heatmap_html, result.url_stats, result.email_send).export(fpath)

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _build_heatmap(self, job_id: str) -> HeatmapResult:
        logger.info("Generating heatmap for Job ID %s", job_id)

        send = self._email_api.get_send_by_job_id(job_id)
        if not send:
            raise JobNotFoundError(f"No Send found for Job ID: {job_id}")

        url_stats = self._tracking_api.get_url_stats(job_id, total_sent=send.sent_count)

        # Attempt 1: SOAP Email + Content Builder REST (in get_email_html)
        if not send.html_body and send.email_id:
            logger.info("Attempting HTML retrieval for Email ID=%s (Job=%s)", send.email_id, job_id)
            send.html_body = self._email_api.get_email_html(send.email_id)

        # Attempt 2: Fetch the public PreviewURL SFMC provides on the Send object
        if not send.html_body:
            if send.preview_url:
                logger.info("Fetching email HTML from PreviewURL for Job ID %s — %s", job_id, send.preview_url[:80])
                send.html_body = self._fetch_preview_html(send.preview_url)
                if send.html_body:
                    logger.info("Got email HTML from PreviewURL for Job ID %s (%d chars)", job_id, len(send.html_body))
                else:
                    logger.warning("PreviewURL fetch returned nothing for Job ID %s", job_id)
            else:
                logger.warning("No PreviewURL on Send record for Job ID %s", job_id)

        if not send.html_body:
            logger.warning("All HTML retrieval methods exhausted for Job ID %s; using placeholder", job_id)
            send.html_body = _placeholder_html(send)

        heatmap_html = HeatmapGenerator(send.html_body, url_stats).generate()

        return HeatmapResult(
            email_send=send,
            url_stats=url_stats,
            heatmap_html=heatmap_html,
        )

    def _fetch_preview_html(self, preview_url: str) -> Optional[str]:
        """GET the Send's PreviewURL to retrieve the fully rendered email HTML."""
        try:
            resp = make_session().get(preview_url, timeout=30)
            if resp.ok and resp.text:
                return resp.text
            logger.debug("PreviewURL returned %s", resp.status_code)
        except Exception as exc:
            logger.warning("Could not fetch PreviewURL: %s", exc)
        return None


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _placeholder_html(send: EmailSend) -> str:
    """Minimal HTML shown when no email HTML is available."""
    return f"""<!DOCTYPE html>
<html><head><title>{send.email_name}</title></head>
<body style="font-family:Arial;padding:20px;">
  <h2>{send.subject}</h2>
  <p><em>Email HTML body was not available from SFMC for this send.
  Click overlay has been applied to the URL statistics table instead.</em></p>
</body></html>"""


class ConfigurationError(Exception):
    """Raised when required SFMC credentials are missing."""


class JobNotFoundError(Exception):
    """Raised when no Send record exists for the requested Job ID."""
