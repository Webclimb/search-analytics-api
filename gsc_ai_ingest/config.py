"""`config.toml` loading and validation (SP-4, SP-7).

Read with the standard-library `tomllib` (SP-7). Config is trusted after PR
review but is still validated: identifiers must match `^[A-Za-z0-9_-]+$`
and the write dataset must be `seo_ai` (SP-4, SP-5). Values still holding
`__PLACEHOLDER` are refused so an unfilled config fails closed.
"""

from __future__ import annotations

import datetime as dt
import re
import tomllib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .constants import IDENTIFIER_RE, SEARCH_TYPES

_ID = Annotated[str, Field(pattern=IDENTIFIER_RE, max_length=1024)]
_PLACEHOLDER = "__PLACEHOLDER"
_SITE_URL_RE = re.compile(r"^(sc-domain:[a-z0-9.-]+|https?://[a-z0-9.-]+(:\d+)?/[^\s]*)$")


class ConfigError(ValueError):
    """Invalid configuration. Exit code 2."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GcpConfig(_Strict):
    project: _ID
    location: Annotated[str, Field(pattern=r"^[A-Za-z0-9-]+$", max_length=64)]
    export_dataset: _ID = "searchconsole"
    target_dataset: Literal["seo_ai"] = "seo_ai"  # SP-5: the only write dataset


class PropertyConfig(_Strict):
    site_url: Annotated[str, Field(max_length=2048)]

    @field_validator("site_url")
    @classmethod
    def _site_url(cls, v: str) -> str:
        if not _SITE_URL_RE.match(v):
            raise ValueError("site_url must be sc-domain:<domain> or an http(s) URL prefix ending in /")
        return v

    @property
    def domain(self) -> str:
        """Host that page URLs must equal or be a subdomain of (SP-3)."""
        if self.site_url.startswith("sc-domain:"):
            return self.site_url.removeprefix("sc-domain:")
        return self.site_url.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]


class ExportMapping(_Strict):
    """Bulk export `search_type` value for an API type, and the first date it is present (F-3.AC-5)."""

    search_type: Annotated[str, Field(pattern=r"^[A-Z_]+$", max_length=64)]
    since: dt.date | None = None


class TypesConfig(_Strict):
    enabled: list[Literal["web", "webMultimodal", "discover"]] = ["web"]
    export: dict[str, ExportMapping] = {"web": ExportMapping(search_type="WEB")}

    @model_validator(mode="after")
    def _check(self) -> TypesConfig:
        if not self.enabled:
            raise ValueError("at least one type must be enabled")
        for t in self.export:
            if t not in SEARCH_TYPES:
                raise ValueError(f"unknown type in [types.export]: {t}")
        if "discover" in self.export:  # F-3.AC-6
            raise ValueError("discover denominators always come from the API; remove types.export.discover")
        return self


class Thresholds(_Strict):
    min_type_impressions: Annotated[int, Field(ge=0)] = 1_000  # A-5
    recon_tolerance_pct: Annotated[float, Field(ge=0, le=100)] = 0.5  # A-5
    lock_ttl_hours: Annotated[int, Field(ge=1, le=24)] = 6  # A-5
    revisit_days: Annotated[int, Field(ge=1, le=31)] = 7  # A-5, F-6.AC-2
    pending_final_days: Annotated[int, Field(ge=0, le=10)] = 3  # F-5.AC-4
    url_row_cap: Annotated[int, Field(ge=1)] = 50_000  # F-2.AC-6, confirm in F-1


class RateLimits(_Strict):
    page_level_per_min: Annotated[int, Field(ge=1, le=60)] = 60  # F-6.AC-5
    other_per_min: Annotated[int, Field(ge=1, le=300)] = 300
    max_retries: Annotated[int, Field(ge=0, le=5)] = 5
    backoff_base_s: Annotated[float, Field(gt=0)] = 2.0
    backoff_cap_s: Annotated[float, Field(gt=0)] = 64.0
    load_quota_pause_s: Annotated[int, Field(ge=0)] = 900


class UrlCategory(_Strict):
    """One row of `url_category_map` (F-7.AC-4). Patterns are RE2 regexes used in views."""

    pattern: Annotated[str, Field(min_length=1, max_length=512)]
    category: Annotated[str, Field(min_length=1, max_length=100)]
    priority: int

    @field_validator("pattern")
    @classmethod
    def _compiles(cls, v: str) -> str:
        # Python `re` approximates RE2; BigQuery is the final judge (see HANDOFF.md).
        try:
            re.compile(v)
        except re.error as exc:
            raise ValueError(f"pattern does not compile: {exc}") from None
        return v


class AppConfig(_Strict):
    gcp: GcpConfig
    properties: Annotated[list[PropertyConfig], Field(min_length=1)]
    types: TypesConfig = TypesConfig()
    thresholds: Thresholds = Thresholds()
    rate_limits: RateLimits = RateLimits()
    url_category: list[UrlCategory] = []


def _find_placeholders(node: object, path: str = "") -> list[str]:
    if isinstance(node, str):
        return [path] if _PLACEHOLDER in node else []
    if isinstance(node, dict):
        return [p for k, v in node.items() for p in _find_placeholders(v, f"{path}.{k}" if path else str(k))]
    if isinstance(node, list):
        return [p for i, v in enumerate(node) for p in _find_placeholders(v, f"{path}[{i}]")]
    return []


def parse(raw: dict[str, object]) -> AppConfig:
    unfilled = _find_placeholders(raw)
    if unfilled:
        raise ConfigError("config has unfilled placeholders: " + ", ".join(unfilled))
    try:
        return AppConfig.model_validate(raw)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None


def load(path: str | Path) -> AppConfig:
    with open(path, "rb") as fh:  # read-only
        raw = tomllib.load(fh)  # SP-7
    return parse(raw)
