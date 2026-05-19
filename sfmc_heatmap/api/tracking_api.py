"""Tracking API — retrieves click events for a given SFMC Job (Send)."""

import logging
from datetime import datetime
from typing import Optional
from collections import defaultdict

from sfmc_heatmap.api.soap_client import SFMCSoapClient
from sfmc_heatmap.api.rest_client import SFMCRestClient
from sfmc_heatmap.models.click_event import ClickEvent
from sfmc_heatmap.models.url_stats import URLStats, HeatLevel

logger = logging.getLogger(__name__)


class TrackingAPI:
    """Fetches URL-level click tracking data for a specific email send.

    Uses the SOAP ClickEvent object exclusively — the REST _Click system data
    view does not support $filter on JobID, so it is unreliable here.
    Unique-click status is computed by deduplicating on (SubscriberKey, URL).
    """

    def __init__(self, rest_client: SFMCRestClient, soap_client: SFMCSoapClient) -> None:
        self._rest = rest_client
        self._soap = soap_client

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def get_click_events(self, job_id: str) -> list[ClickEvent]:
        """Return all ClickEvent records for *job_id*."""
        return self._fetch_via_soap(job_id)

    def get_url_stats(self, job_id: str, total_sent: int = 0) -> list[URLStats]:
        """Aggregate click events into per-URL statistics with heat levels."""
        events = self.get_click_events(job_id)
        if not events:
            return []

        total_clicks_agg: dict[str, int] = defaultdict(int)
        unique_clicks_agg: dict[str, int] = defaultdict(int)
        url_to_alias: dict[str, str] = {}

        for ev in events:
            key = ev.url
            total_clicks_agg[key] += 1
            if ev.is_unique:
                unique_clicks_agg[key] += 1
            if ev.alias and key not in url_to_alias:
                url_to_alias[key] = ev.alias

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
                    total_clicks=total,
                    unique_clicks=unique,
                    click_share_pct=round(pct, 2),
                    ctor_pct=round(ctor, 2),
                    heat_level=heat,
                )
            )
        return stats

    # ------------------------------------------------------------------
    # Private: SOAP ClickEvent
    # ------------------------------------------------------------------

    def _fetch_via_soap(self, job_id: str) -> list[ClickEvent]:
        """Retrieve ClickEvent objects via the SOAP API."""
        filter_xml = f"""
            <Filter xsi:type="SimpleFilterPart">
                <Property>SendID</Property>
                <SimpleOperator>equals</SimpleOperator>
                <Value>{job_id}</Value>
            </Filter>
        """
        properties = [
            "SendID", "SubscriberKey", "EventDate",
            "URL", "URLID", "BatchID",
        ]
        try:
            raw_events = self._soap.retrieve("ClickEvent", properties, filter_xml)
        except Exception as exc:
            logger.warning("SOAP ClickEvent query failed: %s", exc)
            return []

        # Deduplicate on (subscriber_key, url) — first click per subscriber per URL
        # is "unique", matching SFMC's own definition.
        seen: set[tuple[str, str]] = set()

        events: list[ClickEvent] = []
        for raw in raw_events:
            event_date_str = raw.get("EventDate", "")
            event_date = None
            if event_date_str:
                try:
                    event_date = datetime.fromisoformat(
                        event_date_str.replace("Z", "+00:00")
                    )
                except ValueError:
                    pass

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
                    event_date=event_date,
                    is_unique=is_unique,
                    batch_id=raw.get("BatchID", ""),
                )
            )

        logger.info("SOAP ClickEvent returned %d events for JobID=%s", len(events), job_id)
        return events
