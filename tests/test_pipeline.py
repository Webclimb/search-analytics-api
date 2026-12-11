import datetime as dt
import random

import pytest

from gsc_ai_ingest.bq import BigQueryGateway, BigQueryScopeError, render
from gsc_ai_ingest.config import RateLimits
from gsc_ai_ingest.gsc_client import SearchConsoleClient
from gsc_ai_ingest.pipeline import Pipeline, RunContext
from gsc_ai_ingest.planner import Unit

from .conftest import FakeResponse, FakeSession, rows_for

D = dt.date


class FakeGateway(BigQueryGateway):
    def __init__(self, prior=None, staged=None):
        super().__init__(project="test-project", location="US", target_dataset="seo_ai",
                         export_dataset="searchconsole", client=object())
        self.prior = prior or []
        self.staged = staged or []
        self.writes, self.loads, self.reads = [], [], []

    def read(self, sql, values=None):
        self.reads.append((sql, values))
        if "stage_id = @stage_id" in sql:
            return self.staged
        if "accepted" in sql:
            return []
        return self.prior

    def write(self, sql, values=None, extra_params=()):
        self._assert_targets(sql)
        self.writes.append((sql, values))

    def load_rows(self, table, rows):
        self.loads.append((table, list(rows)))


def _ctx(cfg, gw, responses):
    gsc = SearchConsoleClient(FakeSession(responses), RateLimits(), clock=iter(range(0, 10**9, 1000)).__next__,
                              sleep=lambda s: None, rng=random.Random(0))
    return RunContext(cfg=cfg, gsc=gsc, bq=gw, run_id="r1", last_final=D(2026, 6, 10), run_date=D(2026, 6, 12))


def _unit(**kw):
    base = dict(feature="ai", target_table="searchdata_ai_daily", level="daily", search_type="web",
                scope="generativeAi", source="api", start=D(2026, 6, 1), end=D(2026, 6, 3), dimensions=("date",))
    base.update(kw)
    return Unit(**base)


def test_api_unit_writes_each_date_atomically(cfg):  # F-5.AC-1, F-5.AC-2
    gw = FakeGateway()
    ctx = _ctx(cfg, gw, [FakeResponse(200, rows_for(["2026-06-01", "2026-06-02"]))])
    entries = Pipeline(ctx).run_unit(cfg.properties[0], _unit())
    assert [e.status for e in entries] == ["SUCCESS", "SUCCESS", "EMPTY_CONFIRMED"]
    assert len(gw.loads) == 1 and gw.loads[0][0] == "stg_searchdata_ai_daily"
    row = gw.loads[0][1][0]
    assert row["response_aggregation_type"] == "byProperty" and row["stage_id"] and row["scope"] == "generativeAi"
    swaps = [w for w in gw.writes if "BEGIN TRANSACTION" in w[0]]
    assert len(swaps) == 2
    assert swaps[0][1]["data_date"] == D(2026, 6, 1) and swaps[0][1]["scope"] == "generativeAi"


def test_empty_after_rows_keeps_data(cfg):  # F-5.AC-5
    gw = FakeGateway(prior=[{"d": D(2026, 6, 3), "n": 4, "clicks": 1, "impressions": 9}])
    ctx = _ctx(cfg, gw, [FakeResponse(200, rows_for(["2026-06-01"]))])
    entries = Pipeline(ctx).run_unit(cfg.properties[0], _unit())
    last = entries[-1]
    assert last.status == "ERROR" and last.error_code == "unexpected empty"
    assert all(w[1]["data_date"] != D(2026, 6, 3) for w in gw.writes if w[1])


def test_api_error_writes_nothing(cfg):  # F-5.AC-6
    gw = FakeGateway()
    ctx = _ctx(cfg, gw, [FakeResponse(400, {"error": {"message": "nope"}})])
    entries = Pipeline(ctx).run_unit(cfg.properties[0], _unit())
    assert {e.status for e in entries} == {"ERROR"} and not gw.loads and not gw.writes


def test_branded_ineligible_skips(cfg):  # F-4.AC-2
    gw = FakeGateway()
    ctx = _ctx(cfg, gw, [])
    u = _unit(feature="branded", target_table="searchdata_branded_daily", scope="overall",
              dimensions=("date", "brandedClassification"))
    entries = Pipeline(ctx).run_unit(cfg.properties[0], u, branded_eligible=False)
    assert {e.status for e in entries} == {"SKIPPED_INELIGIBLE"} and not gw.writes


def test_export_unit(cfg):  # F-3.AC-1
    gw = FakeGateway(staged=[{"d": D(2026, 6, 1), "n": 1, "clicks": 5, "impressions": 50}])
    ctx = _ctx(cfg, gw, [])
    u = _unit(scope="overall", source="bulk_export", start=D(2026, 6, 1), end=D(2026, 6, 1))
    entries = Pipeline(ctx).run_unit(cfg.properties[0], u)
    assert entries[0].status == "SUCCESS" and entries[0].new_clicks == 5
    agg_sql, params = gw.writes[0]
    assert "`test-project.searchconsole.searchdata_site_impression`" in agg_sql
    assert params["export_search_type"] == "WEB"


def test_write_outside_seo_ai_rejected():  # SP-5 (functional)
    gw = FakeGateway()
    with pytest.raises(BigQueryScopeError):
        gw._assert_targets("DELETE FROM `test-project.searchconsole.searchdata_site_impression` WHERE TRUE")
    with pytest.raises(BigQueryScopeError):
        gw.target("not_a_table")
    with pytest.raises(BigQueryScopeError):
        render("SELECT * FROM {t}", t="`x.y.z`")
