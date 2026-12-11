"""The single HTTP layer of the job (SP-1).

Every outbound request — Search Console, BigQuery, OAuth tokeninfo and the
metadata server — goes through a session built here. `send()` is the method
requests calls for the first request and for every redirect, so checking there
covers both. Hosts outside SECURITY_SPEC §4 are refused before connecting.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import requests
from google.auth.transport.requests import AuthorizedSession
from google.auth.transport.requests import Request as AuthRequest

from .constants import ALLOWED_ORIGINS

DEFAULT_TIMEOUT_S = 120


class EgressBlocked(RuntimeError):
    """Raised before connecting to a host outside the allowlist (SP-1)."""


def check_url(url: str) -> None:
    """Raise EgressBlocked unless scheme and host are in SECURITY_SPEC §4 (SP-1)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    scheme = parts.scheme.lower()
    if parts.username or parts.password:
        raise EgressBlocked("userinfo in URL is not allowed")
    if parts.port is not None and parts.port not in (443 if scheme == "https" else 80,):
        raise EgressBlocked(f"port not allowed: {parts.port}")
    if (scheme, host) not in ALLOWED_ORIGINS:
        raise EgressBlocked(f"host not in allowlist: {scheme}://{host}")


class _AllowlistMixin:
    def send(self, request: requests.PreparedRequest, **kwargs: Any) -> requests.Response:  # SP-1
        check_url(request.url or "")
        kwargs.setdefault("timeout", DEFAULT_TIMEOUT_S)
        return super().send(request, **kwargs)  # type: ignore[misc]


class AllowlistedSession(_AllowlistMixin, requests.Session):
    """Unauthenticated session: metadata server and tokeninfo only."""

    def __init__(self) -> None:
        super().__init__()
        self.trust_env = False  # ignore proxy/netrc environment settings


class AllowlistedAuthorizedSession(_AllowlistMixin, AuthorizedSession):
    """Authenticated session for Search Console and BigQuery.

    `max_refresh_attempts=1`: on 401 the token is refreshed once, then the
    request fails (SECURITY_SPEC §7).
    """

    def __init__(self, credentials: Any) -> None:
        super().__init__(
            credentials,
            max_refresh_attempts=1,
            auth_request=AuthRequest(session=AllowlistedSession()),
        )
        self.trust_env = False


def auth_request() -> AuthRequest:
    """google-auth transport for token refresh, routed through the allowlist (SP-1)."""
    return AuthRequest(session=AllowlistedSession())
