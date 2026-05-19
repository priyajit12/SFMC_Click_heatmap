"""Email Studio API — fetches sent emails and their HTML content."""

import logging
from typing import Optional
from datetime import datetime, timezone

from sfmc_heatmap.api.soap_client import SFMCSoapClient
from sfmc_heatmap.api.rest_client import SFMCRestClient
from sfmc_heatmap.models.email_send import EmailSend

logger = logging.getLogger(__name__)


class EmailStudioAPI:
    """Provides access to sent emails (Jobs) and their HTML content via SFMC.

    Uses the SOAP API for ``Send`` and ``Email`` objects, which are not
    fully accessible through REST.
    """

    def __init__(self, soap_client: SFMCSoapClient, rest_client: SFMCRestClient) -> None:
        self._soap = soap_client
        self._rest = rest_client

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def get_sent_emails(
        self,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 200,
    ) -> list[EmailSend]:
        """Return a list of email sends (jobs) ordered by send date descending.

        Args:
            start_date: ISO-8601 date string lower bound (inclusive).
            end_date:   ISO-8601 date string upper bound (inclusive).
            limit:      Maximum number of results to return (default 200).
        """
        filter_xml = self._build_date_filter(start_date, end_date)
        properties = [
            "ID",
            "Email.ID",
            "EmailName",
            "Subject",
            "SendDate",
            "NumberSent",
            "NumberDelivered",
            "NumberTargeted",
            "UniqueOpens",
            "UniqueClicks",
            "NumberErrored",
            "FromName",
            "FromAddress",
            "Status",
            "PreviewURL",
        ]

        raw_sends = self._soap.retrieve("Send", properties, filter_xml)
        sends = [self._map_send(r) for r in raw_sends]

        # Sort most-recent first and respect limit
        sends.sort(key=lambda s: s.send_date or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        return sends[:limit]

    def get_email_html(self, email_id: str) -> Optional[str]:
        """Fetch the HTML body of an Email object.

        Tries three sources in order:
        1. SOAP Email object (QueryAllAccounts for cross-BU emails).
        2. Content Builder REST asset by ID.
        3. Content Builder REST asset by legacyId filter.
        """
        if not email_id:
            return None

        # 1. SOAP Email retrieve — QueryAllAccounts covers parent-BU emails
        filter_xml = f"""
            <Filter xsi:type="SimpleFilterPart">
                <Property>ID</Property>
                <SimpleOperator>equals</SimpleOperator>
                <Value>{email_id}</Value>
            </Filter>
        """
        try:
            results = self._soap.retrieve(
                "Email", ["ID", "Name", "HTMLBody", "Subject"],
                filter_xml, query_all_accounts=True,
            )
            if results:
                html = results[0].get("HTMLBody")
                if html:
                    return html
                logger.debug("SOAP Email ID=%s found but HTMLBody empty; trying REST", email_id)
            else:
                logger.debug("SOAP Email ID=%s not found; trying REST Content Builder", email_id)
        except Exception as exc:
            logger.debug("SOAP Email retrieve failed for %s: %s", email_id, exc)

        # 2. Content Builder REST — direct asset ID lookup
        try:
            data = self._rest.get(f"asset/v1/content/assets/{email_id}")
            html = (
                data.get("views", {}).get("html", {}).get("content")
                or data.get("content")
            )
            if html:
                logger.info("Got email HTML from CB asset (direct) for ID=%s", email_id)
                return html
        except Exception as exc:
            logger.debug("CB direct asset lookup failed for %s: %s", email_id, exc)

        # 3. Content Builder REST — filter by legacyId
        try:
            data = self._rest.get(
                "asset/v1/content/assets",
                params={"$filter": f"legacyData.legacyId eq {email_id}", "$pageSize": 1},
            )
            items = data.get("items", [])
            if items:
                html = (
                    items[0].get("views", {}).get("html", {}).get("content")
                    or items[0].get("content")
                )
                if html:
                    logger.info("Got email HTML from CB legacyId for ID=%s", email_id)
                    return html
        except Exception as exc:
            logger.debug("CB legacyId lookup failed for %s: %s", email_id, exc)

        logger.warning("Could not retrieve HTML for Email ID=%s from any source", email_id)
        return None

    def get_send_by_job_id(self, job_id: str) -> Optional[EmailSend]:
        """Fetch a single Send record by its JobID."""
        filter_xml = f"""
            <Filter xsi:type="SimpleFilterPart">
                <Property>ID</Property>
                <SimpleOperator>equals</SimpleOperator>
                <Value>{job_id}</Value>
            </Filter>
        """
        properties = [
            "ID", "Email.ID", "EmailName", "Subject",
            "SendDate", "NumberSent", "NumberDelivered", "NumberTargeted",
            "UniqueOpens", "UniqueClicks", "FromName", "FromAddress", "Status",
            "PreviewURL",
        ]
        results = self._soap.retrieve("Send", properties, filter_xml)
        if not results:
            return None
        send = self._map_send(results[0])
        send.html_body = self.get_email_html(send.email_id) if send.email_id else None
        return send

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _map_send(raw: dict) -> EmailSend:
        email_node = raw.get("Email") or {}
        email_id = email_node.get("ID") if isinstance(email_node, dict) else None

        send_date_str = raw.get("SendDate")
        send_date: Optional[datetime] = None
        if send_date_str:
            try:
                send_date = datetime.fromisoformat(send_date_str.replace("Z", "+00:00"))
            except ValueError:
                logger.debug("Could not parse SendDate: %s", send_date_str)

        return EmailSend(
            job_id=raw.get("ID", ""),
            email_id=email_id or "",
            email_name=raw.get("EmailName") or "",
            subject=raw.get("Subject") or "",
            send_date=send_date,
            sent_count=_int(raw.get("NumberSent")),
            delivered_count=_int(raw.get("NumberDelivered")),
            open_count=0,
            unique_opens=_int(raw.get("UniqueOpens")),
            unique_clicks=_int(raw.get("UniqueClicks")),
            from_name=raw.get("FromName") or "",
            from_address=raw.get("FromAddress") or "",
            status=raw.get("Status") or "",
            preview_url=raw.get("PreviewURL") or "",
        )

    @staticmethod
    def _build_date_filter(start_date: Optional[str], end_date: Optional[str]) -> Optional[str]:
        if not start_date and not end_date:
            return None

        if start_date and end_date:
            return f"""
                <Filter xsi:type="ComplexFilterPart">
                    <LeftOperand xsi:type="SimpleFilterPart">
                        <Property>SendDate</Property>
                        <SimpleOperator>greaterThanOrEqual</SimpleOperator>
                        <DateValue>{start_date}</DateValue>
                    </LeftOperand>
                    <LogicalOperator>AND</LogicalOperator>
                    <RightOperand xsi:type="SimpleFilterPart">
                        <Property>SendDate</Property>
                        <SimpleOperator>lessThanOrEqual</SimpleOperator>
                        <DateValue>{end_date}</DateValue>
                    </RightOperand>
                </Filter>
            """
        if start_date:
            return f"""
                <Filter xsi:type="SimpleFilterPart">
                    <Property>SendDate</Property>
                    <SimpleOperator>greaterThanOrEqual</SimpleOperator>
                    <DateValue>{start_date}</DateValue>
                </Filter>
            """
        return f"""
            <Filter xsi:type="SimpleFilterPart">
                <Property>SendDate</Property>
                <SimpleOperator>lessThanOrEqual</SimpleOperator>
                <DateValue>{end_date}</DateValue>
            </Filter>
        """


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
