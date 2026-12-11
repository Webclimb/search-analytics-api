"""Credentials from the metadata server and the startup scope check (SP-2).

The runtime SA is attached by Cloud Run; there are no key files (SECURITY_SPEC §5).
Credentials are built directly from `compute_engine.Credentials` instead of
`google.auth.default()`, so no key-file or gcloud lookup happens and the
metadata server is reached by hostname only (SP-1).
"""

from __future__ import annotations

from collections.abc import Iterable

from google.auth import compute_engine
from pydantic import BaseModel, ConfigDict

from . import http
from .constants import REQUESTED_SCOPES, SCOPE_WEBMASTERS_RO, SCOPE_WEBMASTERS_RW, TOKENINFO_URL


class ScopeError(RuntimeError):
    """Token scopes violate SP-2. Exit code 2."""


class TokenInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")
    scope: str = ""
    email: str | None = None


def check_scopes(scopes: Iterable[str]) -> None:
    """SP-2: refuse a token that carries read-write webmasters or lacks webmasters.readonly."""
    granted = set(scopes)
    if SCOPE_WEBMASTERS_RW in granted:
        raise ScopeError("token carries the read-write webmasters scope")
    if SCOPE_WEBMASTERS_RO not in granted:
        raise ScopeError("token lacks the webmasters.readonly scope")


def runtime_credentials() -> compute_engine.Credentials:
    """Metadata-server credentials limited to the two scopes in SECURITY_SPEC §5."""
    creds = compute_engine.Credentials(scopes=list(REQUESTED_SCOPES))
    creds.refresh(http.auth_request())
    return creds


def verify_token_scopes(creds: compute_engine.Credentials) -> TokenInfo:
    """Read token info and apply SP-2. The token goes in the POST body, never the URL (SP-6)."""
    session = http.AllowlistedSession()
    resp = session.post(TOKENINFO_URL, data={"access_token": creds.token})
    if resp.status_code != 200:
        raise ScopeError(f"tokeninfo returned HTTP {resp.status_code}")
    info = TokenInfo.model_validate(resp.json())
    check_scopes(info.scope.split())
    return info
