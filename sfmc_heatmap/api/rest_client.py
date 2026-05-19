"""Thin wrapper around SFMC REST API that injects auth headers automatically."""

import logging
from typing import Any, Optional
import requests
from requests import Response

from sfmc_heatmap.auth import SFMCAuthenticator
from sfmc_heatmap.utils.http import make_session

logger = logging.getLogger(__name__)


class SFMCRestClient:
    """HTTP client for SFMC REST API.

    Handles authentication injection, base-URL construction, and basic error
    raising so callers only deal with parsed JSON or SFMCAPIError exceptions.
    """

    def __init__(self, authenticator: SFMCAuthenticator, rest_base_url: str) -> None:
        self._auth = authenticator
        self._base_url = rest_base_url.rstrip("/")
        self._session = make_session()

    # ------------------------------------------------------------------
    # Public HTTP verbs
    # ------------------------------------------------------------------

    def get(
        self,
        endpoint: str,
        params: Optional[dict] = None,
        **kwargs: Any,
    ) -> dict:
        resp = self._request("GET", endpoint, params=params, **kwargs)
        return resp.json()

    def post(self, endpoint: str, json: Optional[dict] = None, **kwargs: Any) -> dict:
        resp = self._request("POST", endpoint, json=json, **kwargs)
        return resp.json()

    def get_paginated(
        self,
        endpoint: str,
        params: Optional[dict] = None,
        page_key: str = "items",
    ) -> list:
        """Follow SFMC REST pagination until all pages are consumed."""
        results: list = []
        url: Optional[str] = None
        current_params = params or {}

        while True:
            if url:
                resp = self._session.get(url, headers=self._headers(), timeout=60)
                resp.raise_for_status()
                data = resp.json()
            else:
                data = self.get(endpoint, params=current_params)

            page_items = data.get(page_key, [])
            results.extend(page_items)

            next_page = data.get("links", {}).get("next", {}).get("href")
            if not next_page:
                break
            url = next_page

        return results

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _request(self, method: str, endpoint: str, **kwargs: Any) -> Response:
        url = endpoint if endpoint.startswith("http") else f"{self._base_url}/{endpoint.lstrip('/')}"
        headers = kwargs.pop("headers", {})
        headers.update(self._headers())

        logger.debug("%s %s", method, url)
        resp = self._session.request(method, url, headers=headers, timeout=60, **kwargs)

        if resp.status_code == 401:
            # Token may have been revoked externally — force refresh and retry once
            self._auth.invalidate()
            headers.update(self._headers())
            resp = self._session.request(method, url, headers=headers, timeout=60, **kwargs)

        if not resp.ok:
            raise SFMCAPIError(
                f"REST {method} {url} failed [{resp.status_code}]: {resp.text}"
            )
        return resp

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self._auth.get_access_token()}",
            "Content-Type": "application/json",
        }


class SFMCAPIError(Exception):
    """Raised when the SFMC REST API returns an error response."""
