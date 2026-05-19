"""Shared HTTP session factory with SSL verification disabled for testing."""

import ssl
import urllib3
import requests
from requests.adapters import HTTPAdapter

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class _NoSSLAdapter(HTTPAdapter):
    """HTTPAdapter that fully disables SSL verification for urllib3 v2.x on Windows.

    session.verify=False alone is insufficient on Windows with corporate
    SSL-inspection proxies (Zscaler, etc.) because urllib3 v2.x still applies
    its own hostname/cert checks on top of the SSL context. We must pass
    assert_hostname=False and cert_reqs=CERT_NONE as poolmanager kwargs too.
    """

    def init_poolmanager(self, *args, **kwargs):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS)  # more permissive than PROTOCOL_TLS_CLIENT
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        kwargs["ssl_context"] = ctx
        kwargs["assert_hostname"] = False
        kwargs["cert_reqs"] = ssl.CERT_NONE
        super().init_poolmanager(*args, **kwargs)

    def proxy_manager_for(self, proxy, **kwargs):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        kwargs["ssl_context"] = ctx
        kwargs["assert_hostname"] = False
        kwargs["cert_reqs"] = ssl.CERT_NONE
        return super().proxy_manager_for(proxy, **kwargs)


def make_session() -> requests.Session:
    """Return a requests Session with SSL verification fully disabled."""
    session = requests.Session()
    session.verify = False
    adapter = _NoSSLAdapter()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session
