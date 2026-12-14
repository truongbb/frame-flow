"""HTTP client for daemons on this machine only (R2-8).

The client never consults the environment (``trust_env=False``: no HTTP(S)_PROXY, ALL_PROXY,
NETRC or SSL overrides), has no proxy mounts, never follows redirects, and only accepts a base
URL whose host is the literal loopback address ``127.0.0.1`` or ``::1``. The name ``localhost``
is refused: name resolution is outside our control.

Trust assumption: the daemon runs on this machine under the user's account. Loopback proves
where the bytes go, not what the daemon does with them.
"""

from __future__ import annotations

import httpx

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1"})


class NotLoopback(ValueError):
    pass


def require_loopback_url(base_url: str) -> httpx.URL:
    try:
        url = httpx.URL(base_url)
    except (httpx.InvalidURL, TypeError, ValueError):
        raise NotLoopback("Invalid URL") from None
    if url.scheme != "http" or url.host not in LOOPBACK_HOSTS:
        raise NotLoopback("Only http://127.0.0.1 or http://[::1] is allowed")
    if url.userinfo or url.query or url.fragment or url.path not in ("", "/"):
        raise NotLoopback("The local URL takes no path, credentials or query")
    return url


def make_loopback_client(base_url: str, *, timeout: httpx.Timeout) -> httpx.Client:
    url = require_loopback_url(base_url)
    return httpx.Client(
        base_url=url,
        timeout=timeout,
        trust_env=False,
        follow_redirects=False,
        mounts={},
        transport=httpx.HTTPTransport(retries=0),
    )
