"""Entry point: `python -m gsc_ai_ingest [flags]`.

Order of operations (fail closed, SECURITY_SPEC §7):
  1. config + arguments          -> exit 2 if invalid
  2. token scope check (SP-2)    -> exit 2
  3. run-lock check, read only   -> exit 3, no Search Console calls (F-5.AC-7)
  4. sites.list (F-1.AC-1)       -> exit 2, first Search Console call
  5. dataset locations (F-1.AC-2)-> exit 2, before any write
  6. acquire lock (first write)  -> exit 3 if lost the race
  7. work; release lock; exit 1 if any slice ended ERROR (F-6.AC-6)
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import sys
import uuid
from collections.abc import Callable, Sequence

from google.api_core import exceptions as gexc

from . import auth, config, http, sql
from .bq import BigQueryGateway, render
from .constants import (
    AI_START,
    ERROR,
    EXIT_ERROR,
    EXIT_LOCKED,
    EXIT_OK,
    EXIT_PREFLIGHT,
    FEATURES,
    LEVELS,
    LOCK_ID,
    SCOPES,
    SEARCH_TYPES,
)
from .gsc_client import ApiError, SearchConsoleClient
from .logging_setup import configure, describe_exception, log
from .pipeline import Pipeline, RunContext
from .planner import (
    PlanError,
    is_monthly_repull_day,
    plan_units,
    previous_month,
    scheduled_window,
    validate_requested_window,
)
from .probe import run_probe

LOG = logging.getLogger("gsc_ai_ingest")
ALLOWED_PERMISSIONS = frozenset({"siteOwner", "siteFullUser", "siteRestrictedUser"})  # F-1.AC-1
DEFAULT_CONFIG = os.environ.get("GSC_AI_CONFIG", "config.toml")


class Preflight(RuntimeError):
    """Preflight failure. Exit code 2."""


class LockHeld(RuntimeError):
    """Another execution holds the run lock. Exit code 3."""


def _csv(choices: Sequence[str]) -> Callable[[str], list[str]]:
    def parse(value: str) -> list[str]:
        items = [v.strip() for v in value.split(",") if v.strip()]
        bad = [v for v in items if v not in choices]
        if bad or not items:
            raise argparse.ArgumentTypeError(f"allowed: {','.join(choices)}")
        return items
    return parse


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gsc_ai_ingest", description="Search Console AI + branded supplement to BigQuery")
    p.add_argument("--config", default=DEFAULT_CONFIG)
    p.add_argument("--probe", action="store_true", help="capability probe only (F-1.AC-3..7)")
    p.add_argument("--start", type=dt.date.fromisoformat)
    p.add_argument("--end", type=dt.date.fromisoformat)
    p.add_argument("--types", type=_csv(SEARCH_TYPES))
    p.add_argument("--levels", type=_csv(LEVELS), default=list(LEVELS))
    p.add_argument("--scopes", type=_csv(SCOPES), default=list(SCOPES))
    p.add_argument("--features", type=_csv(FEATURES), default=list(FEATURES))
    return p


def last_final_date(gsc: SearchConsoleClient, site_url: str, domain: str, today: dt.date) -> dt.date:
    """Latest date from an overall, date-only `web` request, dataState final, over the previous 10 days."""
    res = gsc.query_all(site_url=site_url, property_domain=domain, start=today - dt.timedelta(days=10),
                        end=today, dimensions=("date",), search_type="web", scope="overall")
    dates = [r.data_date for r in res.rows if r.data_date]
    if not dates:
        raise Preflight("no final data in the previous 10 days")
    return max(dates)


def _check_lock_free(bq: BigQueryGateway, ttl_hours: int) -> None:
    rows = bq.read(render(sql.LOCK_CHECK, lock=bq.target("run_lock")), {"lock_id": LOCK_ID, "ttl_hours": ttl_hours})
    if rows:
        raise LockHeld("run lock held")


def _acquire_lock(bq: BigQueryGateway, run_id: str, ttl_hours: int) -> None:
    try:
        bq.write(render(sql.LOCK_ACQUIRE, lock=bq.target("run_lock")),
                 {"lock_id": LOCK_ID, "run_id": run_id, "ttl_hours": ttl_hours})
    except gexc.GoogleAPIError as exc:
        # Lock held, or a concurrent transaction conflicted (SECURITY_SPEC §8).
        raise LockHeld(f"could not acquire run lock: {type(exc).__name__}") from None


def _release_lock(bq: BigQueryGateway, run_id: str) -> None:
    try:
        bq.write(render(sql.LOCK_RELEASE, lock=bq.target("run_lock")), {"lock_id": LOCK_ID, "run_id": run_id})
    except gexc.GoogleAPIError as exc:
        log(LOG, logging.ERROR, "lock release failed; it expires after the TTL", error=describe_exception(exc))


def preflight_property(gsc: SearchConsoleClient, site_urls: Sequence[str]) -> None:
    """F-1.AC-1: every configured siteUrl is listed with an allowed permission level."""
    entries = {e.siteUrl: e.permissionLevel for e in gsc.sites_list().siteEntry}
    for site in site_urls:
        if entries.get(site) not in ALLOWED_PERMISSIONS:
            raise Preflight(f"property not accessible: {site}")


def preflight_locations(bq: BigQueryGateway) -> None:
    """F-1.AC-2: seo_ai and the bulk export dataset are in the same location."""
    if bq.dataset_location(bq.target_dataset) != bq.dataset_location(bq.export_dataset):
        raise Preflight("seo_ai location differs from the bulk export dataset location")


def run(argv: Sequence[str] | None = None) -> int:
    configure()
    args = build_parser().parse_args(argv)
    run_id = uuid.uuid4().hex
    try:
        cfg = config.load(args.config)
    except (OSError, config.ConfigError) as exc:
        log(LOG, logging.ERROR, "invalid config", error=str(exc))
        return EXIT_PREFLIGHT

    types = args.types or list(cfg.types.enabled)
    not_enabled = sorted(set(types) - set(cfg.types.enabled))
    if not_enabled:  # F-1.AC-6: enabling a type is a config change, never a flag
        log(LOG, logging.ERROR, "types not enabled in config", types=",".join(not_enabled))
        return EXIT_PREFLIGHT
    if (args.start is None) != (args.end is None):
        log(LOG, logging.ERROR, "--start and --end go together")
        return EXIT_PREFLIGHT
    if args.start is not None:
        try:
            validate_requested_window(args.start, args.end, args.features)
        except PlanError as exc:
            log(LOG, logging.ERROR, str(exc))
            return EXIT_PREFLIGHT

    log(LOG, logging.INFO, "run start", run_id=run_id, probe=args.probe)

    try:
        creds = auth.runtime_credentials()
        auth.verify_token_scopes(creds)  # SP-2
    except auth.ScopeError as exc:
        log(LOG, logging.ERROR, "scope check failed", error=str(exc))
        return EXIT_PREFLIGHT
    except Exception as exc:  # noqa: BLE001 - token fetch errors must be redacted (SP-6)
        log(LOG, logging.ERROR, "credential error", error=describe_exception(exc))
        return EXIT_PREFLIGHT

    session = http.AllowlistedAuthorizedSession(creds)  # SP-1: the one session for both APIs
    gsc = SearchConsoleClient(session, cfg.rate_limits)
    bq = BigQueryGateway(project=cfg.gcp.project, location=cfg.gcp.location, target_dataset=cfg.gcp.target_dataset,
                         export_dataset=cfg.gcp.export_dataset, credentials=creds, http_session=session)
    ttl = cfg.thresholds.lock_ttl_hours

    try:
        _check_lock_free(bq, ttl)
        preflight_property(gsc, [p.site_url for p in cfg.properties])
        preflight_locations(bq)
        _acquire_lock(bq, run_id, ttl)
    except LockHeld as exc:
        log(LOG, logging.ERROR, str(exc), run_id=run_id)
        return EXIT_LOCKED
    except (Preflight, ApiError) as exc:
        log(LOG, logging.ERROR, "preflight failed", error=str(exc))
        return EXIT_PREFLIGHT
    except gexc.GoogleAPIError as exc:
        log(LOG, logging.ERROR, "preflight failed", error=describe_exception(exc))
        return EXIT_PREFLIGHT

    try:
        return _work(args, cfg, gsc, bq, run_id, types)
    except Preflight as exc:
        log(LOG, logging.ERROR, "preflight failed", error=str(exc))
        return EXIT_PREFLIGHT
    except Exception as exc:  # noqa: BLE001 - logged redacted, then non-zero exit (F-6.AC-6)
        log(LOG, logging.ERROR, "run failed", run_id=run_id, error=describe_exception(exc))
        return EXIT_ERROR
    finally:
        _release_lock(bq, run_id)


def _work(args: argparse.Namespace, cfg: config.AppConfig, gsc: SearchConsoleClient, bq: BigQueryGateway,
          run_id: str, types: list[str]) -> int:
    today = dt.datetime.now(dt.UTC).date()
    any_error = False
    for prop in cfg.properties:
        lfd = last_final_date(gsc, prop.site_url, prop.domain, today)
        ctx = RunContext(cfg=cfg, gsc=gsc, bq=bq, run_id=run_id, last_final=lfd, run_date=today)
        pipe = Pipeline(ctx)

        if args.probe:
            run_probe(ctx, prop)
            continue

        pipe.prepare_staging()
        pipe.sync_url_categories()

        windows: list[tuple[dt.date, dt.date]] = []
        if args.start is not None:
            if args.end > lfd:
                raise Preflight(f"--end is after the last final date {lfd.isoformat()}")
            windows.append((args.start, args.end))
        else:
            windows.append(scheduled_window(lfd, cfg.thresholds.revisit_days))  # F-6.AC-2
            if is_monthly_repull_day(today):  # F-6.AC-3
                ps, pe = previous_month(today)
                if pe >= AI_START or "branded" in args.features:
                    windows.append((ps, pe))

        branded_ok = "branded" not in args.features or pipe.probe_accepted("G-3", prop.site_url)
        for start, end in windows:
            units = plan_units(cfg, start=start, end=end, types=types, levels=args.levels,
                               scopes=args.scopes, features=args.features)
            log(LOG, logging.INFO, "window planned", start=str(start), end=str(end), units=len(units))
            for unit in units:
                entries = pipe.run_unit(prop, unit, branded_eligible=branded_ok)
                pipe.write_log(entries)
                any_error |= any(e.status == ERROR for e in entries)

        # F-4.AC-3: rolling 28-day branded query extract on the 5th, only if G-4 was accepted.
        if (args.start is None and "branded" in args.features and is_monthly_repull_day(today)
                and branded_ok and pipe.probe_accepted("G-4", prop.site_url)):
            entries = pipe.run_branded_query(prop, (lfd - dt.timedelta(days=27), lfd))
            pipe.write_log(entries)
            any_error |= any(e.status == ERROR for e in entries)

        log(LOG, logging.INFO, "property done", requests=gsc.request_count, **dict(ctx.status_counts))
    return EXIT_ERROR if any_error else EXIT_OK


def main() -> None:
    sys.exit(run())
