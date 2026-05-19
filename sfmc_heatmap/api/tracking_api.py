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

    Strategy:
    1. Try SFMC REST data view ``_Click`` via the Data extension rows endpoint.
    2. Fall back to SOAP ``ClickEvent`` tracking objects if REST returns nothing.
    """

    def __init__(self, rest_client: SFMCRestClient, soap_client: SFMCSoapClient) -> None:
        self._rest = rest_client
        self._soap = soap_client

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def get_click_events(self, job_id: str) -> list[ClickEvent]:
        """Return all ClickEvent records for *job_id*."""
        events = self._fetch_via_rest(job_id)
        if not events:
            logger.info("REST _Click returned no data for JobID=%s — trying SOAP", job_id)
            events = self._fetch_via_soap(job_id)
        return events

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
    # Private: REST data view _Click
    # ------------------------------------------------------------------

    def _fetch_via_rest(self, job_id: str) -> list[ClickEvent]:
        """Query the _Click system data view via REST."""
        try:
            endpoint = "data/v1/customobjectdata/key/_Click/rowset"
            params = {"$filter": f"JobID eq {job_id}", "$pageSize": 2500}
            data = self._rest.get(endpoint, params=params)
            rows = data.get("items", [])

            events: list[ClickEvent] = []
            for row in rows:
                vals = {k.lower(): v for k, v in row.get("values", {}).items()}
                events.append(self._map_rest_row(vals, job_id))

            # Handle pagination manually if needed
            page = data
            while page.get("count", 0) == page.get("pageSize", 2500):
                page_num = page.get("page", 1) + 1
                page_params = {**params, "$page": page_num}
                page = self._rest.get(endpoint, params=page_params)
                for row in page.get("items", []):
                    vals = {k.lower(): v for k, v in row.get("values", {}).items()}
                    events.append(self._map_rest_row(vals, job_id))

            logger.info("REST _Click returned %d events for JobID=%s", len(events), job_id)
            return events

        except Exception as exc:
            logger.warning("REST _Click query failed: %s", exc)
            return []

    @staticmethod
    def _map_rest_row(vals: dict, job_id: str) -> ClickEvent:
        event_date_str = vals.get("eventdate") or vals.get("event_date") or ""
        event_date: Optional[datetime] = None
        if event_date_str:
            try:
                event_date = datetime.fromisoformat(event_date_str.replace("Z", "+00:00"))
            except ValueError:
                pass

        is_unique_raw = vals.get("isunique", "false")
        is_unique = str(is_unique_raw).lower() in ("true", "1", "yes")

        return ClickEvent(
            job_id=vals.get("jobid", job_id),
            subscriber_key=vals.get("subscriberkey", ""),
            subscriber_id=vals.get("subscriberid", ""),
            url=vals.get("url", ""),
            alias=vals.get("alias", ""),
            event_date=event_date,
            is_unique=is_unique,
            batch_id=vals.get("batchid", ""),
        )

    # ------------------------------------------------------------------
    # Private: SOAP ClickEvent fallback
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
            "SendID", "SubscriberKey", "SubscriberID", "EventDate",
            "URL", "URLID", "BatchID", "IsUnique",
        ]
        try:
            raw_events = self._soap.retrieve("ClickEvent", properties, filter_xml)
        except Exception as exc:
            logger.warning("SOAP ClickEvent query failed: %s", exc)
            return []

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

            is_unique_raw = raw.get("IsUnique", "false")
            is_unique = str(is_unique_raw).lower() in ("true", "1")

            events.append(
                ClickEvent(
                    job_id=raw.get("SendID", job_id),
                    subscriber_key=raw.get("SubscriberKey", ""),
                    subscriber_id=raw.get("SubscriberID", ""),
                    url=raw.get("URL", ""),
                    alias=str(raw.get("URLID", "")),
                    event_date=event_date,
                    is_unique=is_unique,
                    batch_id=raw.get("BatchID", ""),
                )
            )

        logger.info("SOAP ClickEvent returned %d events for JobID=%s", len(events), job_id)
        return events
