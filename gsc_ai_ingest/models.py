"""Boundary validation of Search Analytics API responses (SP-3) and the output row schema.

Any failing row raises `SliceValidationError`, which fails the whole slice so
nothing is written (SP-3, SECURITY_SPEC §7). Error messages name the row index
and field only, never the value (SP-6).
"""

from __future__ import annotations

import datetime as dt
import math
import re
from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, StrictStr, ValidationError

from .constants import BRANDED_VALUES, DEVICES, MAX_STRING_LEN, ROW_LIMIT

_COUNTRY_RE = re.compile(r"^[a-z]{3}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_AGG_RE = re.compile(r"^[A-Za-z]{1,64}$")


class SliceValidationError(ValueError):
    """A response failed SP-3. The slice is logged ERROR and nothing is written."""


# ---------------------------------------------------------------- raw response
class ApiRow(BaseModel):
    model_config = ConfigDict(extra="ignore")
    keys: list[Annotated[StrictStr, Field(max_length=MAX_STRING_LEN)]] = []
    clicks: StrictInt | StrictFloat
    impressions: StrictInt | StrictFloat
    position: StrictInt | StrictFloat | None = None


class ApiResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    rows: Annotated[list[ApiRow], Field(max_length=ROW_LIMIT)] = []
    responseAggregationType: Annotated[StrictStr, Field(max_length=64)] | None = None


class SitesListEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    siteUrl: Annotated[StrictStr, Field(max_length=MAX_STRING_LEN)]
    permissionLevel: Annotated[StrictStr, Field(max_length=64)]


class SitesListResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    siteEntry: list[SitesListEntry] = []


# ---------------------------------------------------------------- output rows
class NormalizedRow(BaseModel):
    """One validated row, keyed by output column name. Fields absent from the request stay None."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    data_date: dt.date | None = None
    url: Annotated[str, Field(max_length=MAX_STRING_LEN)] | None = None
    country: Annotated[str, Field(pattern=r"^[a-z]{3}$")] | None = None
    device: Annotated[str, Field(pattern=r"^(DESKTOP|MOBILE|TABLET)$")] | None = None
    branded_classification: Annotated[str, Field(pattern=r"^(BRANDED|NON_BRANDED)$")] | None = None
    query: Annotated[str, Field(max_length=MAX_STRING_LEN)] | None = None
    clicks: Annotated[int, Field(ge=0)]
    impressions: Annotated[int, Field(ge=0)]
    position: float | None = None


def _count(value: int | float, field: str, idx: int) -> int:
    """F-2.AC-4: non-negative and integral. `12.0` -> 12; `12.5` fails."""
    if isinstance(value, bool):
        raise SliceValidationError(f"row {idx}: {field} has wrong type")
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise SliceValidationError(f"row {idx}: {field} is not integral")
        value = int(value)
    if value < 0:
        raise SliceValidationError(f"row {idx}: {field} is negative")
    return value


def _page(value: str, domain: str, idx: int) -> str:
    """SP-3: http(s) URL whose host is the property domain or a subdomain of it."""
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").lower()
    except ValueError:
        raise SliceValidationError(f"row {idx}: page is not a URL") from None
    if parts.scheme not in ("http", "https") or not host:
        raise SliceValidationError(f"row {idx}: page is not an http(s) URL")
    if parts.username or parts.password:
        raise SliceValidationError(f"row {idx}: page has userinfo")
    d = domain.lower()
    if host != d and not host.endswith("." + d):
        raise SliceValidationError(f"row {idx}: page host outside property")
    return value


def validate_response(
    payload: Any,
    *,
    dimensions: tuple[str, ...],
    start: dt.date,
    end: dt.date,
    property_domain: str,
) -> tuple[list[NormalizedRow], str | None]:
    """Validate one API page against SP-3. Returns normalized rows and responseAggregationType."""
    try:
        resp = ApiResponse.model_validate(payload)
    except ValidationError as exc:
        # Report locations only; pydantic messages can echo input values (SP-6).
        locs = sorted({".".join(str(p) for p in e["loc"][:2]) for e in exc.errors()})[:5]
        raise SliceValidationError(f"response schema invalid at {locs}") from None

    agg = resp.responseAggregationType
    if agg is not None and not _AGG_RE.match(agg):
        raise SliceValidationError("responseAggregationType has unexpected form")

    out: list[NormalizedRow] = []
    for idx, row in enumerate(resp.rows):
        if len(row.keys) != len(dimensions):  # F-2.AC-3
            raise SliceValidationError(f"row {idx}: keys length {len(row.keys)} != {len(dimensions)} dimensions")
        fields: dict[str, Any] = {}
        for dim, key in zip(dimensions, row.keys, strict=True):
            if dim == "date":
                if not _DATE_RE.match(key):
                    raise SliceValidationError(f"row {idx}: date malformed")
                try:
                    d = dt.date.fromisoformat(key)
                except ValueError:
                    raise SliceValidationError(f"row {idx}: date malformed") from None
                if not start <= d <= end:
                    raise SliceValidationError(f"row {idx}: date outside requested window")
                fields["data_date"] = d
            elif dim == "country":
                c = key.lower()  # F-3.AC-4
                if not _COUNTRY_RE.match(c):
                    raise SliceValidationError(f"row {idx}: country malformed")
                fields["country"] = c
            elif dim == "device":
                v = key.upper()  # F-3.AC-4
                if v not in DEVICES:
                    raise SliceValidationError(f"row {idx}: device not allowed")
                fields["device"] = v
            elif dim == "page":
                fields["url"] = _page(key, property_domain, idx)  # F-2.AC-3: page -> url
            elif dim == "brandedClassification":
                if key not in BRANDED_VALUES:
                    raise SliceValidationError(f"row {idx}: branded_classification not allowed")
                fields["branded_classification"] = key
            elif dim == "query":
                fields["query"] = key
            else:
                raise SliceValidationError(f"row {idx}: unexpected dimension")
        fields["clicks"] = _count(row.clicks, "clicks", idx)
        fields["impressions"] = _count(row.impressions, "impressions", idx)
        if row.position is not None:
            if not math.isfinite(float(row.position)) or row.position < 0:
                raise SliceValidationError(f"row {idx}: position invalid")
            fields["position"] = float(row.position)
        try:
            out.append(NormalizedRow(**fields))
        except ValidationError:
            raise SliceValidationError(f"row {idx}: output schema invalid") from None
    return out, agg


def validate_sites_list(payload: Any) -> SitesListResponse:
    try:
        return SitesListResponse.model_validate(payload)
    except ValidationError:
        raise SliceValidationError("sites.list response schema invalid") from None
