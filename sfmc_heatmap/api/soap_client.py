"""SFMC SOAP API client for objects not exposed through the REST API.

Uses raw XML construction rather than a WSDL library to keep dependencies lean.
Implements the Retrieve, Create, and Update operations from the ExactTarget SOAP API.
"""

import logging
from typing import Any, Optional
import requests
from xml.etree import ElementTree as ET

from sfmc_heatmap.auth import SFMCAuthenticator
from sfmc_heatmap.utils.http import make_session

logger = logging.getLogger(__name__)

_NS = {
    "env": "http://schemas.xmlsoap.org/soap/envelope/",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
    "xsd": "http://www.w3.org/2001/XMLSchema",
    "s": "http://exacttarget.com/wsdl/partnerAPI",
}

# Register namespaces so ElementTree serialises them cleanly
for prefix, uri in _NS.items():
    ET.register_namespace(prefix, uri)


class SFMCSoapClient:
    """Thin SFMC SOAP API client that wraps Retrieve requests.

    All public methods return plain Python dicts/lists so callers never need
    to touch XML.
    """

    def __init__(self, authenticator: SFMCAuthenticator, soap_endpoint: str) -> None:
        self._auth = authenticator
        self._endpoint = soap_endpoint
        self._session = make_session()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def retrieve(
        self,
        object_type: str,
        properties: list[str],
        filter_xml: Optional[str] = None,
        query_all_accounts: bool = False,
    ) -> list[dict]:
        """Retrieve SFMC objects of *object_type* with the given *properties*.

        Args:
            object_type: SFMC object name e.g. ``Send``, ``Email``, ``ClickEvent``.
            properties: List of property names to fetch.
            filter_xml: Optional raw ``<Filter>`` XML snippet.
            query_all_accounts: Set to True to enable QueryAllAccounts.

        Returns:
            List of dicts mapping property name → value.
        """
        results: list[dict] = []
        request_id: Optional[str] = None

        while True:
            soap_body = self._build_retrieve_request(
                object_type, properties, filter_xml, request_id, query_all_accounts
            )
            response_xml = self._post(soap_body)
            items, request_id, more_data = self._parse_retrieve_response(response_xml)
            results.extend(items)
            if not more_data:
                break

        return results

    # ------------------------------------------------------------------
    # Private XML helpers
    # ------------------------------------------------------------------

    def _build_retrieve_request(
        self,
        object_type: str,
        properties: list[str],
        filter_xml: Optional[str],
        continue_request_id: Optional[str],
        query_all_accounts: bool,
    ) -> str:
        props_xml = "".join(f"<Properties>{p}</Properties>" for p in properties)
        filter_block = " ".join((filter_xml or "").split())
        qa_block = "<QueryAllAccounts>true</QueryAllAccounts>" if query_all_accounts else ""

        if continue_request_id:
            body_inner = (
                "<RetrieveRequest>"
                f"<ObjectType>{object_type}</ObjectType>"
                f"<ContinueRequest>{continue_request_id}</ContinueRequest>"
                f"{props_xml}"
                f"{qa_block}"
                "</RetrieveRequest>"
            )
        else:
            body_inner = (
                "<RetrieveRequest>"
                f"<ObjectType>{object_type}</ObjectType>"
                f"{props_xml}"
                f"{filter_block}"
                f"{qa_block}"
                "</RetrieveRequest>"
            )

        return self._envelope("RetrieveRequestMsg", body_inner)

    def _envelope(self, action: str, body_inner: str) -> str:
        """Build a clean single-line SOAP envelope.

        The XML declaration MUST be the very first character — any leading
        whitespace before <?xml ...?> causes SFMC to return 400 Bad Request.
        """
        token = self._auth.get_access_token()
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<env:Envelope '
            'xmlns:env="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
            'xmlns:s="http://exacttarget.com/wsdl/partnerAPI">'
            '<env:Header>'
            f'<fueloauth xmlns="http://exacttarget.com">{token}</fueloauth>'
            '</env:Header>'
            '<env:Body>'
            f'<{action} xmlns="http://exacttarget.com/wsdl/partnerAPI">'
            f'{body_inner}'
            f'</{action}>'
            '</env:Body>'
            '</env:Envelope>'
        )

    def _post(self, soap_xml: str) -> str:
        headers = {
            "Content-Type": "text/xml; charset=UTF-8",
            "SOAPAction": "Retrieve",
            # Connection: close prevents proxy/server from resetting pooled connections
            # mid-response, which causes FileNotFoundError on Windows Python 3.13.
            "Connection": "close",
        }
        logger.debug("SOAP POST to %s", self._endpoint)
        # Fresh session per call — avoids reusing a TCP connection that a
        # corporate SSL-inspection proxy already closed on its side.
        session = make_session()
        resp = session.post(
            self._endpoint, data=soap_xml.encode("utf-8"), headers=headers, timeout=120
        )
        if not resp.ok:
            raise SFMCSoapError(
                f"SOAP request failed [{resp.status_code}]: {resp.text[:500]}"
            )
        return resp.text

    def _parse_retrieve_response(
        self, xml_text: str
    ) -> tuple[list[dict], Optional[str], bool]:
        """Parse a RetrieveResponseMsg into (items, requestId, moreData)."""
        root = ET.fromstring(xml_text)
        ns = "http://exacttarget.com/wsdl/partnerAPI"

        body = root.find(f"{{http://schemas.xmlsoap.org/soap/envelope/}}Body")
        response = body.find(f"{{{ns}}}RetrieveResponseMsg")  # type: ignore[union-attr]

        if response is None:
            fault = body.find("{http://schemas.xmlsoap.org/soap/envelope/}Fault")  # type: ignore[union-attr]
            if fault is not None:
                fault_str = fault.find("faultstring")
                msg = fault_str.text if fault_str is not None else ET.tostring(fault, encoding="unicode")
                raise SFMCSoapError(f"SOAP Fault: {msg}")
            return [], None, False

        overall_status_el = response.find(f"{{{ns}}}OverallStatus")
        overall_status = (overall_status_el.text or "") if overall_status_el is not None else ""

        more_data = overall_status == "MoreDataAvailable"

        # Surface SFMC-side errors instead of silently returning an empty list.
        if overall_status and overall_status not in ("OK", "MoreDataAvailable"):
            request_status_el = response.find(f"{{{ns}}}RequestStatus")
            detail = request_status_el.text if request_status_el is not None else ""
            results_msg = response.find(f"{{{ns}}}Results/{{{ns}}}StatusMessage")
            if results_msg is not None and results_msg.text:
                detail = f"{detail} {results_msg.text}".strip()
            raise SFMCSoapError(
                f"SOAP retrieve failed — OverallStatus='{overall_status}'"
                + (f": {detail}" if detail else "")
            )

        request_id_el = response.find(f"{{{ns}}}RequestID")
        request_id = request_id_el.text if request_id_el is not None else None

        items: list[dict] = []
        for result_el in response.findall(f"{{{ns}}}Results"):
            item: dict[str, Any] = {}
            self._element_to_dict(result_el, item, ns)
            items.append(item)

        return items, request_id, more_data

    def _element_to_dict(self, element: ET.Element, target: dict, ns: str) -> None:
        """Recursively flatten an XML element into a flat dict."""
        for child in element:
            tag = child.tag.replace(f"{{{ns}}}", "")
            if len(child) == 0:
                target[tag] = child.text
            else:
                nested: dict = {}
                self._element_to_dict(child, nested, ns)
                target[tag] = nested


class SFMCSoapError(Exception):
    """Raised when the SFMC SOAP API returns a fault or error."""
