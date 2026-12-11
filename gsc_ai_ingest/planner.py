"""Windows, chunking, work units and slice status rules (F-2.AC-1, F-4.AC-1, F-5.AC-4, F-6)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from .config import AppConfig
from .constants import (
    AI_START,
    BRANDED_START,
    EMPTY_CONFIRMED,
    ERROR,
    LEVEL_DIMENSIONS,
    LEVEL_TABLE,
    PENDING_FINAL,
    SCOPE_AI,
    SCOPE_OVERALL,
    SOURCE_API,
    SOURCE_EXPORT,
    SUCCESS,
    TRUNCATION_SUSPECTED,
)


class PlanError(ValueError):
    """Invalid run request (F-6.AC-4). Exit code 2."""


@dataclass(frozen=True)
class Unit:
    """One request (or one export aggregation) covering [start, end]; written per date as slices."""

    feature: str  # ai | recon | branded | branded_query
    target_table: str
    level: str  # daily | site | url | query
    search_type: str
    scope: str
    source: str
    start: dt.date
    end: dt.date
    dimensions: tuple[str, ...]


def daterange(start: dt.date, end: dt.date) -> Iterator[dt.date]:
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def chunks(start: dt.date, end: dt.date, days: int) -> Iterator[tuple[dt.date, dt.date]]:
    d = start
    while d <= end:
        e = min(end, d + dt.timedelta(days=days - 1))
        yield d, e
        d = e + dt.timedelta(days=1)


def scheduled_window(last_final: dt.date, revisit_days: int) -> tuple[dt.date, dt.date]:
    """F-6.AC-2: [last final date - 6, last final date] with the default 7-day revisit."""
    return last_final - dt.timedelta(days=revisit_days - 1), last_final


def previous_month(run_date: dt.date) -> tuple[dt.date, dt.date]:
    """F-6.AC-3: the full previous calendar month."""
    first_this = run_date.replace(day=1)
    last_prev = first_this - dt.timedelta(days=1)
    return last_prev.replace(day=1), last_prev


def is_monthly_repull_day(run_date: dt.date) -> bool:
    return run_date.day == 5  # F-6.AC-3, F-4.AC-3


def validate_requested_window(start: dt.date, end: dt.date, features: Sequence[str]) -> None:
    """F-6.AC-4: dates before a feature's start are rejected with a message."""
    if end < start:
        raise PlanError("--end is before --start")
    if ("ai" in features or "recon" in features) and start < AI_START:
        raise PlanError(f"AI data starts {AI_START.isoformat()}; --start {start.isoformat()} rejected")
    if "branded" in features and start < BRANDED_START:
        raise PlanError(f"branded data starts {BRANDED_START.isoformat()}; --start {start.isoformat()} rejected")


def overall_source(cfg: AppConfig, search_type: str, day: dt.date) -> str:
    """F-3.AC-1/2/5/6: bulk export when the type is mapped and present on that date, else API."""
    if search_type == "discover":  # F-3.AC-6
        return SOURCE_API
    mapping = cfg.types.export.get(search_type)
    if mapping is None:
        return SOURCE_API
    if mapping.since is not None and day < mapping.since:
        return SOURCE_API
    return SOURCE_EXPORT


def _api_level_units(
    feature: str, table: str, level: str, search_type: str, scope: str, start: dt.date, end: dt.date
) -> list[Unit]:
    dims = LEVEL_DIMENSIONS[level]
    if level == "daily":
        spans = [(start, end)]  # whole window in one call
    elif level == "site":
        spans = list(chunks(start, end, 7))  # <= 7-day chunks
    else:
        spans = list(chunks(start, end, 1))  # one day per request
    return [Unit(feature, table, level, search_type, scope, SOURCE_API, s, e, dims) for s, e in spans]


def plan_units(
    cfg: AppConfig,
    *,
    start: dt.date,
    end: dt.date,
    types: Sequence[str],
    levels: Sequence[str],
    scopes: Sequence[str],
    features: Sequence[str],
) -> list[Unit]:
    """All work units for a window. Dates are clipped to each feature's start date."""
    units: list[Unit] = []
    if "ai" in features:
        ai_start = max(start, AI_START)
        if ai_start <= end:
            for t in types:
                for level in levels:
                    table = LEVEL_TABLE[level]
                    if SCOPE_AI in scopes:
                        units += _api_level_units("ai", table, level, t, SCOPE_AI, ai_start, end)
                    if SCOPE_OVERALL in scopes:
                        units += _overall_units(cfg, table, level, t, ai_start, end)
    if "recon" in features and "web" in types:
        r_start = max(start, AI_START)
        if r_start <= end:  # F-3.AC-3: API overall, date-only, web
            units.append(
                Unit("recon", "recon_overall_daily", "daily", "web", SCOPE_OVERALL, SOURCE_API, r_start, end, ("date",))
            )
    if "branded" in features:
        b_start = max(start, BRANDED_START)
        if b_start <= end:  # F-4.AC-1
            if "daily" in levels:
                units.append(Unit("branded", "searchdata_branded_daily", "daily", "web", SCOPE_OVERALL, SOURCE_API,
                                  b_start, end, ("date", "brandedClassification")))
            if "url" in levels:
                for s, e in chunks(b_start, end, 1):
                    units.append(Unit("branded", "searchdata_branded_url", "url", "web", SCOPE_OVERALL, SOURCE_API,
                                      s, e, ("date", "page", "brandedClassification")))
    return units


def _overall_units(cfg: AppConfig, table: str, level: str, t: str, start: dt.date, end: dt.date) -> list[Unit]:
    """Split the window into runs of consecutive dates with the same source (F-3.AC-5)."""
    units: list[Unit] = []
    run_start = start
    run_source = overall_source(cfg, t, start)
    for d in daterange(start + dt.timedelta(days=1), end + dt.timedelta(days=1)):
        src = overall_source(cfg, t, d) if d <= end else None
        if src != run_source:
            seg_end = d - dt.timedelta(days=1)
            if run_source == SOURCE_EXPORT:
                units.append(Unit("ai", table, level, t, SCOPE_OVERALL, SOURCE_EXPORT, run_start, seg_end,
                                  LEVEL_DIMENSIONS[level]))
            else:
                units += _api_level_units("ai", table, level, t, SCOPE_OVERALL, run_start, seg_end)
            run_start, run_source = d, src  # type: ignore[assignment]
    return units


def decide_status(
    *,
    new_rows: int,
    prior_rows: int,
    day: dt.date,
    last_final: dt.date,
    level: str,
    pending_final_days: int,
    url_row_cap: int,
) -> tuple[str, bool, str | None]:
    """Status for one slice and whether to write it (F-2.AC-6, F-5.AC-4, F-5.AC-5).

    Returns (status, write, error_code).
    """
    if new_rows > 0:
        if level == "url" and new_rows >= url_row_cap:
            return TRUNCATION_SUSPECTED, True, None
        return SUCCESS, True, None
    if prior_rows > 0:
        return ERROR, False, "unexpected empty"  # existing rows kept
    if (last_final - day).days < pending_final_days:
        return PENDING_FINAL, False, None
    return EMPTY_CONFIRMED, False, None
