"""Shared HTTP session factory with SSL verification disabled for testing."""

import ssl
import urllib3
import requests
from requests.adapters import HTTPAdapter

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class _NoSSLAdapter(HTTPAdapter):
    """HTTPAdapter that fully disables SSL cert verification at the context level.

    Required on Windows where session.verify=False alone is insufficient when
    a corporate SSL-inspection proxy (e.g. Zscaler) intercepts connections.
    """

    def init_poolmanager(self, *args, **kwargs):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        kwargs["ssl_context"] = ctx
        super().init_poolmanager(*args, **kwargs)

    def proxy_manager_for(self, proxy, **kwargs):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        kwargs["ssl_context"] = ctx
        return super().proxy_manager_for(proxy, **kwargs)


def make_session() -> requests.Session:
    """Return a requests Session with SSL verification fully disabled."""
    session = requests.Session()
    session.verify = False
    adapter = _NoSSLAdapter()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session
