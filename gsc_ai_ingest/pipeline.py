"""Extraction and slice-atomic load (F-2, F-3, F-4, F-5)."""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from google.api_core import exceptions as gexc

from . import sql
from .bq import BigQueryGateway, render, struct_array
from .config import AppConfig, PropertyConfig
from .constants import (
    DATA_STATE_FINAL,
    EMPTY_CONFIRMED,
    ERROR,
    FACT_TABLES,
    SCOPE_OVERALL,
    SKIPPED_INELIGIBLE,
    SOURCE_API,
    STAGING_PREFIX,
    SUCCESS,
)
from .gsc_client import ApiError, SearchConsoleClient
from .logging_setup import describe_exception, log, redact
from .models import NormalizedRow, SliceValidationError
from .planner import Unit, daterange, decide_status

LOG = logging.getLogger(__name__)


@dataclass
class SliceLog:
    target_table: str
    data_date: dt.date
    site_url: str
    search_type: str | None
    scope: str | None
    source: str | None
    level: str | None
    status: str
    row_count: int | None = None
    page_count: int | None = None
    prev_clicks: int | None = None
    prev_impressions: int | None = None
    new_clicks: int | None = None
    new_impressions: int | None = None
    error_code: str | None = None
    error_message: str | None = None  # redacted, no row content (SP-6)


@dataclass
class Totals:
    n: int = 0
    clicks: int = 0
    impressions: int = 0


@dataclass
class RunContext:
    cfg: AppConfig
    gsc: SearchConsoleClient
    bq: BigQueryGateway
    run_id: str
    last_final: dt.date
    run_date: dt.date
    status_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))


def _now_iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat()


def _totals_by_date(rows: list[dict[str, Any]]) -> dict[dt.date, Totals]:
    out: dict[dt.date, Totals] = {}
    for r in rows:
        d = r["d"]
        out[d] = Totals(int(r["n"] or 0), int(r["clicks"] or 0), int(r["impressions"] or 0))
    return out


def _key_values(unit: Unit, site_url: str) -> dict[str, Any]:
    """Slice-key values other than the date column, per target table."""
    spec = sql.TABLE_SPECS[unit.target_table]
    all_vals = {"site_url": site_url, "search_type": unit.search_type, "scope": unit.scope, "source": unit.source}
    return {k: all_vals[k] for k in spec.key[1:]}


class Pipeline:
    def __init__(self, ctx: RunContext) -> None:
        self.ctx = ctx
        self.bq = ctx.bq

    # ------------------------------------------------------------ setup
    def prepare_staging(self) -> None:
        """Run-scoped staging tables, expiring after 1 day (SPEC §5, F-5.AC-1)."""
        for table in FACT_TABLES:
            self.bq.write(
                render(sql.create_staging(), stg=self.bq.target(STAGING_PREFIX + table), target=self.bq.target(table))
            )

    def sync_url_categories(self) -> None:
        """Replace `url_category_map` with the reviewed patterns from config (F-7.AC-4)."""
        cats = self.ctx.cfg.url_category
        if not cats:
            log(LOG, logging.WARNING, "no url_category entries in config; url_category_map left unchanged")
            return
        rows = [c.model_dump() for c in cats]
        param = struct_array("rows", rows, (("pattern", "STRING"), ("category", "STRING"), ("priority", "INT64")))
        self.bq.write(render(sql.CATEGORY_SYNC, map=self.bq.target("url_category_map")), extra_params=[param])

    # ------------------------------------------------------------ branded gate
    def probe_accepted(self, probe_id: str, site_url: str) -> bool:
        rows = self.bq.read(
            render(sql.PROBE_LATEST, probe=self.bq.target("capability_probe")),
            {"probe_id": probe_id, "site_url": site_url},
        )
        return bool(rows) and bool(rows[0]["accepted"]) and int(rows[0]["row_count"] or 0) > 0

    # ------------------------------------------------------------ units
    def run_unit(self, prop: PropertyConfig, unit: Unit, *, branded_eligible: bool = True) -> list[SliceLog]:
        if unit.feature == "branded" and not branded_eligible:  # F-4.AC-2
            return [self._entry(unit, prop, d, SKIPPED_INELIGIBLE, error_code="G-3 not accepted")
                    for d in daterange(unit.start, unit.end)]

        spec = sql.TABLE_SPECS[unit.target_table]
        keys = _key_values(unit, prop.site_url)
        target = self.bq.target(unit.target_table)
        stg = self.bq.target(STAGING_PREFIX + unit.target_table)
        stage_id = uuid.uuid4().hex
        page_count: int | None = None

        try:
            prior = _totals_by_date(
                self.bq.read(render(sql.prior_totals(spec), target=target),
                             {"start": unit.start, "end": unit.end, **keys})
            )
            if unit.source == SOURCE_API:
                result = self.ctx.gsc.query_all(
                    site_url=prop.site_url, property_domain=prop.domain, start=unit.start, end=unit.end,
                    dimensions=unit.dimensions, search_type=unit.search_type, scope=unit.scope,
                )
                page_count = result.page_count
                staged = self._stage_api_rows(unit, prop, result.rows, result.aggregation_type, stage_id)
            else:
                staged = self._stage_export(unit, prop, stg, stage_id)
        except (ApiError, SliceValidationError, gexc.GoogleAPIError) as exc:
            err_code, err_msg, page = _error_details(exc)
            log(LOG, logging.ERROR, "unit failed", table=unit.target_table, level=unit.level,
                search_type=unit.search_type, scope=unit.scope, start=str(unit.start), end=str(unit.end),
                error_code=err_code, page_index=page)
            return [self._entry(unit, prop, d, ERROR, error_code=err_code, error_message=err_msg, page_count=page)
                    for d in daterange(unit.start, unit.end)]

        entries: list[SliceLog] = []
        for d in daterange(unit.start, unit.end):
            new = staged.get(d, Totals())
            old = prior.get(d, Totals())
            status, write, code = decide_status(
                new_rows=new.n, prior_rows=old.n, day=d, last_final=self.ctx.last_final, level=unit.level,
                pending_final_days=self.ctx.cfg.thresholds.pending_final_days,
                url_row_cap=self.ctx.cfg.thresholds.url_row_cap,
            )
            msg: str | None = None
            if write:
                try:
                    self.bq.write(render(sql.slice_swap(spec), target=target, stg=stg),
                                  {spec.date_col: d, **keys, "stage_id": stage_id})
                except gexc.GoogleAPIError as exc:  # COMMIT did not return: prior data kept
                    status, code, msg = ERROR, "commit failed", redact(describe_exception(exc))
            entries.append(self._entry(
                unit, prop, d, status, row_count=new.n, page_count=page_count,
                prev=old, new=new, error_code=code, error_message=msg,
            ))
        return entries

    def run_branded_query(self, prop: PropertyConfig, window: tuple[dt.date, dt.date]) -> list[SliceLog]:
        """F-4.AC-3: rolling 28-day [query, brandedClassification] snapshot. Only called if G-4 accepted."""
        table = "searchdata_branded_query"
        spec = sql.TABLE_SPECS[table]
        snap = self.ctx.run_date
        unit = Unit("branded_query", table, "query", "web", SCOPE_OVERALL, SOURCE_API, snap, snap,
                    ("query", "brandedClassification"))
        target, stg = self.bq.target(table), self.bq.target(STAGING_PREFIX + table)
        stage_id = uuid.uuid4().hex
        try:
            prior_n = int(self.bq.read(render(sql.PRIOR_SLICE_ROWS, target=target),
                                       {"snapshot_date": snap, "site_url": prop.site_url})[0]["n"])
            result = self.ctx.gsc.query_all(
                site_url=prop.site_url, property_domain=prop.domain, start=window[0], end=window[1],
                dimensions=unit.dimensions, search_type="web", scope=SCOPE_OVERALL,
            )
            meta = {"snapshot_date": snap.isoformat(), "window_start": window[0].isoformat(),
                    "window_end": window[1].isoformat()}
            rows = [self._row_json(spec, unit, prop, r, result.aggregation_type, stage_id, meta) for r in result.rows]
            if rows:
                self.bq.load_rows(STAGING_PREFIX + table, rows)
        except (ApiError, SliceValidationError, gexc.GoogleAPIError) as exc:
            code, msg, page = _error_details(exc)
            return [self._entry(unit, prop, snap, ERROR, error_code=code, error_message=msg, page_count=page)]
        n = len(result.rows)
        if n == 0:
            status = ERROR if prior_n else EMPTY_CONFIRMED
            return [self._entry(unit, prop, snap, status, row_count=0, page_count=result.page_count,
                                error_code="unexpected empty" if prior_n else None)]
        try:
            self.bq.write(render(sql.slice_swap(spec), target=target, stg=stg),
                          {"snapshot_date": snap, "site_url": prop.site_url, "stage_id": stage_id})
        except gexc.GoogleAPIError as exc:
            return [self._entry(unit, prop, snap, ERROR, error_code="commit failed",
                                error_message=redact(describe_exception(exc)))]
        return [self._entry(unit, prop, snap, SUCCESS, row_count=n, page_count=result.page_count)]

    # ------------------------------------------------------------ staging
    def _row_json(
        self, spec: sql.TableSpec, unit: Unit, prop: PropertyConfig, row: NormalizedRow,
        agg: str | None, stage_id: str, extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        base: dict[str, Any] = {
            "site_url": prop.site_url, "search_type": unit.search_type, "scope": unit.scope,
            "source": unit.source, "response_aggregation_type": agg,  # F-2.AC-5
            "data_state": DATA_STATE_FINAL, "run_id": self.ctx.run_id, "imported_at": _now_iso(),
        }
        data = row.model_dump()
        if data.get("data_date") is not None:
            data["data_date"] = data["data_date"].isoformat()
        base.update({k: v for k, v in data.items() if v is not None})
        base.update(extra or {})
        out = {c: base.get(c) for c in spec.columns}
        out["stage_id"] = stage_id
        return out

    def _stage_api_rows(
        self, unit: Unit, prop: PropertyConfig, rows: list[NormalizedRow], agg: str | None, stage_id: str
    ) -> dict[dt.date, Totals]:
        spec = sql.TABLE_SPECS[unit.target_table]
        payload = [self._row_json(spec, unit, prop, r, agg, stage_id) for r in rows]
        if payload:
            self.bq.load_rows(STAGING_PREFIX + unit.target_table, payload)
        totals: dict[dt.date, Totals] = {}
        for r in rows:
            if r.data_date is None:  # date is the first dimension of every dated level
                raise SliceValidationError("row without date in a dated request")
            t = totals.setdefault(r.data_date, Totals())
            t.n += 1
            t.clicks += r.clicks
            t.impressions += r.impressions
        return totals

    def _stage_export(self, unit: Unit, prop: PropertyConfig, stg: Any, stage_id: str) -> dict[dt.date, Totals]:
        """F-3.AC-1: aggregate the bulk export into staging, then read per-date totals."""
        mapping = self.ctx.cfg.types.export[unit.search_type]
        self.bq.write(
            render(sql.EXPORT_AGGREGATE[unit.level], stg=stg,
                   export_site=self.bq.export("searchdata_site_impression"),
                   export_url=self.bq.export("searchdata_url_impression")),
            {"site_url": prop.site_url, "search_type": unit.search_type, "scope": unit.scope,
             "source": unit.source, "data_state": DATA_STATE_FINAL, "run_id": self.ctx.run_id,
             "stage_id": stage_id, "start": unit.start, "end": unit.end,
             "export_search_type": mapping.search_type},
        )
        spec = sql.TABLE_SPECS[unit.target_table]
        return _totals_by_date(self.bq.read(render(sql.staged_totals(spec), stg=stg), {"stage_id": stage_id}))

    # ------------------------------------------------------------ log
    def _entry(
        self, unit: Unit, prop: PropertyConfig, d: dt.date, status: str, *, row_count: int | None = None,
        page_count: int | None = None, prev: Totals | None = None, new: Totals | None = None,
        error_code: str | None = None, error_message: str | None = None,
    ) -> SliceLog:
        self.ctx.status_counts[status] += 1
        return SliceLog(
            target_table=unit.target_table, data_date=d, site_url=prop.site_url, search_type=unit.search_type,
            scope=unit.scope, source=unit.source, level=unit.level, status=status, row_count=row_count,
            page_count=page_count,
            prev_clicks=prev.clicks if prev else None, prev_impressions=prev.impressions if prev else None,
            new_clicks=new.clicks if new else None, new_impressions=new.impressions if new else None,
            error_code=error_code, error_message=error_message,
        )

    def write_log(self, entries: list[SliceLog]) -> None:
        """Append slice statuses to `searchdata_ai_export_log` (F-5.AC-4). Called after COMMITs (F-5.AC-8)."""
        if not entries:
            return
        rows = [{"run_id": self.ctx.run_id, **e.__dict__} for e in entries]
        param = struct_array("entries", rows, sql.LOG_COLUMNS)
        self.bq.write(render(sql.LOG_INSERT, log=self.bq.target("searchdata_ai_export_log")), extra_params=[param])


def _error_details(exc: BaseException) -> tuple[str, str, int | None]:
    if isinstance(exc, ApiError):
        return f"HTTP {exc.status}", exc.api_message, exc.page_index
    if isinstance(exc, SliceValidationError):
        return "validation", redact(exc), None
    return type(exc).__name__, redact(describe_exception(exc)), None
