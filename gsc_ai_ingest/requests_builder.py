"""Search Analytics request bodies (F-2.AC-1, F-2.AC-7, F-4.AC-1)."""

from __future__ import annotations

import datetime as dt
from typing import Any

from .constants import (
    AGGREGATION_AUTO,
    AI_FORBIDDEN_DIMENSIONS,
    ALLOWED_DIMENSIONS,
    DATA_STATE_FINAL,
    ROW_LIMIT,
    SCOPE_AI,
    SCOPE_OVERALL,
    SEARCH_TYPES,
)


class RequestShapeError(ValueError):
    """The requested combination is not allowed by the spec."""


def build_query_body(
    *,
    start: dt.date,
    end: dt.date,
    dimensions: tuple[str, ...],
    search_type: str,
    scope: str,
    start_row: int = 0,
    row_limit: int = ROW_LIMIT,
) -> dict[str, Any]:
    """Body for `searchanalytics.query`.

    F-2.AC-7: `query`, `searchAppearance` and `hour` are never sent with
    scope=generativeAi. Changing that needs an accepted G-5 probe AND a spec
    amendment, so there is deliberately no override flag.
    """
    if search_type not in SEARCH_TYPES:
        raise RequestShapeError(f"search type not allowed: {search_type}")
    if scope not in (SCOPE_OVERALL, SCOPE_AI):
        raise RequestShapeError(f"scope not allowed: {scope}")
    bad = set(dimensions) - ALLOWED_DIMENSIONS
    if bad:
        raise RequestShapeError(f"dimensions not allowed: {sorted(bad)}")
    if scope == SCOPE_AI and AI_FORBIDDEN_DIMENSIONS & set(dimensions):
        raise RequestShapeError("query/searchAppearance/hour may not be sent with scope=generativeAi")
    if end < start:
        raise RequestShapeError("end before start")
    if not 0 < row_limit <= ROW_LIMIT or start_row < 0:
        raise RequestShapeError("row window out of range")

    body: dict[str, Any] = {
        "startDate": start.isoformat(),
        "endDate": end.isoformat(),
        "dimensions": list(dimensions),
        "type": search_type,
        "dataState": DATA_STATE_FINAL,
        "aggregationType": AGGREGATION_AUTO,
        "rowLimit": row_limit,
        "startRow": start_row,
    }
    # PLACEHOLDER(F-1): confirm in the probe how "overall" is expressed. Draft
    # assumes overall = scope omitted (API default) and AI = scope "generativeAi".
    if scope == SCOPE_AI:
        body["scope"] = SCOPE_AI
    return body
