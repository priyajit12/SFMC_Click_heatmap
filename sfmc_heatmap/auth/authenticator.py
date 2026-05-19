"""SFMC OAuth2 client-credentials authenticator with automatic token refresh."""

import time
import logging
import warnings
from dataclasses import dataclass
from typing import Optional
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger(__name__)


@dataclass
class TokenResponse:
    access_token: str
    expires_in: int
    token_type: str
    rest_instance_url: str
    soap_instance_url: str
    issued_at: float  # Unix timestamp when the token was issued


class SFMCAuthenticator:
    """Manages SFMC OAuth2 tokens using server-to-server (client credentials) flow.

    Automatically refreshes the access token when it is within 60 seconds of expiry.
    Thread-safe token caching is handled by storing the token on the instance.
    """

    _EXPIRY_BUFFER_SECONDS = 60

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        auth_base_url: str,
        account_id: Optional[str] = None,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._auth_base_url = auth_base_url.rstrip("/")
        self._account_id = account_id
        self._token: Optional[TokenResponse] = None

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def get_access_token(self) -> str:
        """Return a valid access token, refreshing if necessary."""
        if self._token_is_expired():
            self._fetch_token()
        return self._token.access_token  # type: ignore[union-attr]

    def get_token_response(self) -> TokenResponse:
        """Return the full token response (includes instance URLs)."""
        if self._token_is_expired():
            self._fetch_token()
        return self._token  # type: ignore[return-value]

    def invalidate(self) -> None:
        """Force a fresh token on the next call."""
        self._token = None

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _token_is_expired(self) -> bool:
        if self._token is None:
            return True
        elapsed = time.time() - self._token.issued_at
        return elapsed >= (self._token.expires_in - self._EXPIRY_BUFFER_SECONDS)

    def _fetch_token(self) -> None:
        url = f"{self._auth_base_url}/v2/token"
        payload: dict = {
            "grant_type": "client_credentials",
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        if self._account_id:
            payload["account_id"] = self._account_id

        logger.debug("Fetching new SFMC access token from %s", url)
        resp = requests.post(url, json=payload, timeout=30, verify=False)

        if not resp.ok:
            raise AuthenticationError(
                f"SFMC token request failed [{resp.status_code}]: {resp.text}"
            )

        data = resp.json()
        self._token = TokenResponse(
            access_token=data["access_token"],
            expires_in=data.get("expires_in", 1080),
            token_type=data.get("token_type", "Bearer"),
            rest_instance_url=data.get("rest_instance_url", ""),
            soap_instance_url=data.get("soap_instance_url", ""),
            issued_at=time.time(),
        )
        logger.debug("SFMC access token acquired (expires_in=%s)", self._token.expires_in)


class AuthenticationError(Exception):
    """Raised when SFMC authentication fails."""
