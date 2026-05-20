"""Tracking API — retrieves click events for a given SFMC Job (Send)."""

import logging
from datetime import datetime
from typing import Optional
from collections import defaultdict
from urllib.parse import urlparse

from sfmc_heatmap.api.soap_client import SFMCSoapClient
from sfmc_heatmap.api.rest_client import SFMCRestClient
from sfmc_heatmap.models.click_event import ClickEvent
from sfmc_heatmap.models.url_stats import URLStats, HeatLevel

logger = logging.getLogger(__name__)


def _normalize_url(url: str) -> str:
    """Strip query string and fragment — used as aggregation key.

    All click variants like /page?utm_source=x&sub=123 and /page?sub=456
    collapse to the same /page entry, which is especially important for
    unsubscribe/confirmation URLs that carry per-subscriber tokens.
    """
    try:
        p = urlparse(url)
        return p._replace(query="", fragment="").geturl()
    except Exception:
        return url


class TrackingAPI:
    """Fetches URL-level click tracking data for a specific email send.

    Primary source: SOAP _Click data view (DataExtensionObject[_Click]) — provides
    LinkName (CTA text). Falls back to ClickEvent SOAP object if unavailable.
    Unique-click status is computed by deduplicating on (SubscriberKey, normalised URL).
    URLs are aggregated by their base URL (query strings stripped) so per-subscriber
    tracking tokens don't fragment unsubscribe/confirmation links into separate rows.
    """

    def __init__(self, rest_client: SFMCRestClient, soap_client: SFMCSoapClient) -> None:
        self._rest = rest_client
        self._soap = soap_client

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def get_click_events(self, job_id: str) -> list[ClickEvent]:
        """Return all ClickEvent records for *job_id*, with CTA link names."""
        events = self._fetch_via_click_dataview(job_id)
        if not events:
            logger.info(
                "_Click data view returned nothing; falling back to ClickEvent SOAP for JobID=%s",
                job_id,
            )
            events = self._fetch_via_soap_clickevent(job_id)
        return events

    def get_url_stats(self, job_id: str, total_sent: int = 0) -> list[URLStats]:
        """Aggregate click events into per-URL statistics with heat levels.

        URLs are aggregated by their normalised base URL (no query string).
        Unique clicks are deduped on (SubscriberKey, normalised URL).
        """
        events = self.get_click_events(job_id)
        if not events:
            return []

        total_clicks_agg: dict[str, int] = defaultdict(int)
        unique_clicks_agg: dict[str, int] = defaultdict(int)
        url_to_alias: dict[str, str] = {}
        url_to_link_name: dict[str, str] = {}

        # Re-deduplicate unique clicks on normalised URL to handle
        # per-subscriber query-string variants correctly.
        seen_unique: set[tuple[str, str]] = set()

        for ev in events:
            key = _normalize_url(ev.url)
            total_clicks_agg[key] += 1

            pair = (ev.subscriber_key, key)
            if pair not in seen_unique:
                seen_unique.add(pair)
                unique_clicks_agg[key] += 1

            if ev.alias and key not in url_to_alias:
                url_to_alias[key] = ev.alias
            if ev.link_name and key not in url_to_link_name:
                url_to_link_name[key] = ev.link_name

        overall_max = max(total_clicks_agg.values()) if total_clicks_agg else 1
        total_all_clicks = sum(total_clicks_agg.values())

        stats: list[URLStats] = []
        for url, total in sorted(total_clicks_agg.items(), key=lambda x: -x[1]):
            unique = unique_clicks_agg.get(url, 0)
            pct = (total / total_all_clicks * 100) if total_all_clicks else 0.0
            ctor = (unique / total_sent * 100) if total_sent else 0.0
            heat = HeatLevel.from_ratio(total / overall_max)
            stats.append(
                URLStats(
                    url=url,
                    alias=url_to_alias.get(url, ""),
                    link_text=url_to_link_name.get(url, ""),
                    total_clicks=total,
                    unique_clicks=unique,
                    click_share_pct=round(pct, 2),
                    ctor_pct=round(ctor, 2),
                    heat_level=heat,
                )
            )
        return stats

    # ------------------------------------------------------------------
    # Private: _Click data view (preferred — has LinkName)
    # ------------------------------------------------------------------

    def _fetch_via_click_dataview(self, job_id: str) -> list[ClickEvent]:
        """Query the _Click system data view via SOAP DataExtensionObject.

        Preferred over ClickEvent because it returns LinkName (the CTA text
        label assigned to each link in the email editor).
        """
        filter_xml = (
            "<Filter xsi:type=\"SimpleFilterPart\">"
            "<Property>JobID</Property>"
            "<SimpleOperator>equals</SimpleOperator>"
            f"<Value>{job_id}</Value>"
            "</Filter>"
        )
        properties = [
            "JobID", "BatchID", "SubscriberKey",
            "EventDate", "URL", "IsUnique", "LinkName",
        ]
        try:
            raw_events = self._soap.retrieve(
                "DataExtensionObject[_Click]", properties, filter_xml
            )
        except Exception as exc:
            logger.info("_Click data view SOAP query failed (will use ClickEvent): %s", exc)
            return []

        if not raw_events:
            return []

        events: list[ClickEvent] = []
        for raw in raw_events:
            sub_key = raw.get("SubscriberKey", "")
            url_val = raw.get("URL", "")
            is_unique_raw = str(raw.get("IsUnique", "false")).lower()
            is_unique = is_unique_raw in ("true", "1", "yes")
            link_name = raw.get("LinkName", "") or ""

            events.append(
                ClickEvent(
                    job_id=raw.get("JobID", job_id),
                    subscriber_key=sub_key,
                    url=url_val,
                    link_name=link_name,
                    event_date=_parse_date(raw.get("EventDate", "")),
                    is_unique=is_unique,
                    batch_id=raw.get("BatchID", ""),
                )
            )

        logger.info(
            "_Click data view returned %d events for JobID=%s (link names populated: %d)",
            len(events), job_id, sum(1 for e in events if e.link_name),
        )
        return events

    # ------------------------------------------------------------------
    # Private: SOAP ClickEvent (fallback — no LinkName)
    # ------------------------------------------------------------------

    def _fetch_via_soap_clickevent(self, job_id: str) -> list[ClickEvent]:
        """Retrieve ClickEvent objects via the SOAP API."""
        filter_xml = (
            "<Filter xsi:type=\"SimpleFilterPart\">"
            "<Property>SendID</Property>"
            "<SimpleOperator>equals</SimpleOperator>"
            f"<Value>{job_id}</Value>"
            "</Filter>"
        )
        properties = [
            "SendID", "SubscriberKey", "EventDate",
            "URL", "URLID", "BatchID",
        ]
        try:
            raw_events = self._soap.retrieve("ClickEvent", properties, filter_xml)
        except Exception as exc:
            logger.warning("SOAP ClickEvent query also failed: %s", exc)
            return []

        seen: set[tuple[str, str]] = set()
        events: list[ClickEvent] = []
        for raw in raw_events:
            sub_key = raw.get("SubscriberKey", "")
            url_val = raw.get("URL", "")
            pair = (sub_key, url_val)
            is_unique = pair not in seen
            if is_unique:
                seen.add(pair)

            events.append(
                ClickEvent(
                    job_id=raw.get("SendID", job_id),
                    subscriber_key=sub_key,
                    url=url_val,
                    alias=str(raw.get("URLID", "")),
                    event_date=_parse_date(raw.get("EventDate", "")),
                    is_unique=is_unique,
                    batch_id=raw.get("BatchID", ""),
                )
            )

        logger.info("SOAP ClickEvent returned %d events for JobID=%s", len(events), job_id)
        return events


def _parse_date(date_str: str) -> Optional[datetime]:
    if not date_str:
        return None
    try:
        return datetime.fromisoformat(date_str.replace("Z", "+00:00"))
    except ValueError:
        return None
