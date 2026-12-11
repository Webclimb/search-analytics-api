"""`--probe`: capability probe (F-1.AC-3 to F-1.AC-7). Never enables anything itself (F-1.AC-6)."""

from __future__ import annotations

import datetime as dt
import json
import logging
from typing import Any

from google.api_core import exceptions as gexc

from . import fs, sql
from .bq import render, struct_array
from .config import PropertyConfig
from .constants import AI_START, BRANDED_START, LEVELS, SCOPE_AI, SCOPE_OVERALL, SEARCH_TYPES
from .gsc_client import ApiError
from .logging_setup import log, redact
from .models import SliceValidationError
from .pipeline import RunContext

LOG = logging.getLogger(__name__)

# F-1.AC-4 grouping checks: (probe_id, dimensions, scope)
GATE_PROBES: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("G-3", ("brandedClassification",), SCOPE_OVERALL),
    ("G-4", ("query", "brandedClassification"), SCOPE_OVERALL),
    ("G-5", ("brandedClassification",), SCOPE_AI),
)


def _entry(ctx: RunContext, prop: PropertyConfig, probe_id: str, kind: str, **kw: Any) -> dict[str, Any]:
    row: dict[str, Any] = {c: None for c, _ in sql.PROBE_COLUMNS}
    row.update(run_id=ctx.run_id, probe_id=probe_id, site_url=prop.site_url, probe_kind=kind, **kw)
    return row


def _type_scope_probe(ctx: RunContext, prop: PropertyConfig, t: str, scope: str) -> dict[str, Any]:
    """F-1.AC-3: date-only, AI_START -> last final date."""
    probe_id = f"type:{t}:{scope}"
    try:
        res = ctx.gsc.query_all(site_url=prop.site_url, property_domain=prop.domain, start=AI_START,
                                end=ctx.last_final, dimensions=("date",), search_type=t, scope=scope)
    except ApiError as exc:
        return _entry(ctx, prop, probe_id, "type_scope", search_type=t, scope=scope, dimensions="date",
                      http_status=exc.status, accepted=False, row_count=0, detail=exc.api_message)
    except SliceValidationError as exc:
        return _entry(ctx, prop, probe_id, "type_scope", search_type=t, scope=scope, dimensions="date",
                      http_status=200, accepted=False, row_count=0, detail=redact(exc))
    dates = sorted(r.data_date for r in res.rows if r.data_date)
    impressions = sum(r.impressions for r in res.rows)
    detail = None
    # F-1.AC-6: recommend only; enabling is a reviewed config change.
    if scope == SCOPE_AI and t != "web" and impressions >= ctx.cfg.thresholds.min_type_impressions:
        detail = f"recommend enabling {t}: AI impressions {impressions} >= {ctx.cfg.thresholds.min_type_impressions}"
    return _entry(ctx, prop, probe_id, "type_scope", search_type=t, scope=scope, dimensions="date",
                  http_status=200, accepted=True, row_count=len(res.rows),
                  first_date=dates[0] if dates else None, last_date=dates[-1] if dates else None,
                  clicks=sum(r.clicks for r in res.rows), impressions=impressions, detail=detail)


def _gate_probe(ctx: RunContext, prop: PropertyConfig, probe_id: str, dims: tuple[str, ...], scope: str) -> dict[str, Any]:
    """F-1.AC-4: accepted / rejected (with the 400 message). One small page only."""
    start = max(BRANDED_START, ctx.last_final - dt.timedelta(days=27))
    try:
        res = ctx.gsc.query_all(site_url=prop.site_url, property_domain=prop.domain, start=start,
                                end=ctx.last_final, dimensions=dims, search_type="web", scope=scope,
                                row_limit=10, max_pages=1)
    except ApiError as exc:
        return _entry(ctx, prop, probe_id, "grouping", search_type="web", scope=scope, dimensions=",".join(dims),
                      http_status=exc.status, accepted=False, row_count=0, detail=exc.api_message)
    except SliceValidationError as exc:
        return _entry(ctx, prop, probe_id, "grouping", search_type="web", scope=scope, dimensions=",".join(dims),
                      http_status=200, accepted=False, row_count=0, detail=redact(exc))
    n = len(res.rows)  # row content (incl. query text) is counted, never stored (SP-6)
    return _entry(ctx, prop, probe_id, "grouping", search_type="web", scope=scope, dimensions=",".join(dims),
                  http_status=200, accepted=n > 0, row_count=n, detail=None if n else "no rows")


def _export_probes(ctx: RunContext, prop: PropertyConfig) -> list[dict[str, Any]]:
    bq = ctx.bq
    out: list[dict[str, Any]] = []
    # F-1.AC-5: distinct export search types, and AI-looking export columns (gate G-1).
    types = bq.read(render(sql.EXPORT_SEARCH_TYPES, export_site=bq.export("searchdata_site_impression")),
                    {"since": AI_START})
    names = [str(r["search_type"]) for r in types]
    out.append(_entry(ctx, prop, "export:search_types", "export", row_count=len(names),
                      detail=redact(",".join(names))))
    cols = bq.read(render(sql.EXPORT_AI_COLUMNS, columns=bq.export_columns_view()),
                   {"pattern": sql.AI_COLUMN_PATTERN})
    matches = [f"{r['table_name']}.{r['column_name']}" for r in cols]
    out.append(_entry(ctx, prop, "G-1", "export", accepted=not matches, row_count=len(matches),
                      detail=redact(",".join(matches)) if matches else None))
    if matches:
        log(LOG, logging.WARNING, "G-1: bulk export may now carry AI fields; revisit D-1",
            alert="G-1", matches=len(matches))
    # F-1.AC-7: dry-run the export aggregations for a 7-day window.
    mapping = ctx.cfg.types.export.get("web")
    start = ctx.last_final - dt.timedelta(days=6)
    for level in LEVELS:
        try:
            nbytes = bq.dry_run_bytes(
                render(sql.export_aggregate_select(level), export_site=bq.export("searchdata_site_impression"),
                       export_url=bq.export("searchdata_url_impression")),
                {"site_url": prop.site_url, "search_type": "web", "scope": SCOPE_OVERALL, "source": "bulk_export",
                 "data_state": "final", "run_id": ctx.run_id, "stage_id": "dry-run", "start": start,
                 "end": ctx.last_final, "export_search_type": mapping.search_type if mapping else "WEB"},
            )
            out.append(_entry(ctx, prop, f"dry_run:{level}", "dry_run", bytes_processed=nbytes,
                              first_date=start, last_date=ctx.last_final))
        except gexc.GoogleAPIError as exc:
            out.append(_entry(ctx, prop, f"dry_run:{level}", "dry_run", accepted=False,
                              detail=redact(type(exc).__name__)))
    return out


def run_probe(ctx: RunContext, prop: PropertyConfig) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for t in SEARCH_TYPES:
        for scope in (SCOPE_OVERALL, SCOPE_AI):
            entries.append(_type_scope_probe(ctx, prop, t, scope))
    for probe_id, dims, scope in GATE_PROBES:
        entries.append(_gate_probe(ctx, prop, probe_id, dims, scope))
    entries.extend(_export_probes(ctx, prop))

    param = struct_array("entries", entries, sql.PROBE_COLUMNS)
    ctx.bq.write(render(sql.PROBE_INSERT, probe=ctx.bq.target("capability_probe")), extra_params=[param])

    report = json.dumps({"run_id": ctx.run_id, "site_url": prop.site_url, "probes": entries}, default=str, indent=2)
    fs.write_text(f"probe_{ctx.run_id}.json", report)  # SP-9: /tmp/gsc-ai/ only
    # F-1.AC-3: the report in the job log, one line per probe (log fields are redacted and capped, SP-6).
    for e in entries:
        log(LOG, logging.INFO, "probe result", **{k: v for k, v in e.items() if v is not None})
    return entries
