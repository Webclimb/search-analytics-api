import datetime as dt

import pytest

from gsc_ai_ingest import config
from gsc_ai_ingest.planner import (
    PlanError,
    chunks,
    decide_status,
    overall_source,
    plan_units,
    previous_month,
    scheduled_window,
    validate_requested_window,
)

D = dt.date


def test_scheduled_window():  # F-6.AC-2
    assert scheduled_window(D(2026, 12, 9), 7) == (D(2026, 12, 3), D(2026, 12, 9))


def test_previous_month():  # F-6.AC-3
    assert previous_month(D(2026, 12, 5)) == (D(2026, 11, 1), D(2026, 11, 30))
    assert previous_month(D(2027, 1, 5)) == (D(2026, 12, 1), D(2026, 12, 31))


def test_chunks():
    assert list(chunks(D(2026, 6, 1), D(2026, 6, 10), 7)) == [
        (D(2026, 6, 1), D(2026, 6, 7)), (D(2026, 6, 8), D(2026, 6, 10))]


def test_window_rejections():  # F-6.AC-4
    with pytest.raises(PlanError):
        validate_requested_window(D(2026, 5, 1), D(2026, 6, 1), ["ai"])
    with pytest.raises(PlanError):
        validate_requested_window(D(2026, 2, 1), D(2026, 3, 1), ["branded"])
    validate_requested_window(D(2026, 3, 1), D(2026, 4, 1), ["branded"])


def test_plan_shapes(cfg):  # F-2.AC-1, F-3.AC-1, F-4.AC-1
    units = plan_units(cfg, start=D(2026, 6, 1), end=D(2026, 6, 14), types=["web"],
                       levels=["daily", "site", "url"], scopes=["generativeAi", "overall"],
                       features=["ai", "branded", "recon"])
    ai = [u for u in units if u.feature == "ai" and u.scope == "generativeAi"]
    assert sum(u.level == "daily" for u in ai) == 1
    assert sum(u.level == "site" for u in ai) == 2
    assert sum(u.level == "url" for u in ai) == 14
    overall = [u for u in units if u.feature == "ai" and u.scope == "overall"]
    assert {u.source for u in overall} == {"bulk_export"} and len(overall) == 3
    assert sum(u.feature == "recon" for u in units) == 1
    assert sum(u.target_table == "searchdata_branded_url" for u in units) == 14


def test_clip_to_feature_start(cfg):
    units = plan_units(cfg, start=D(2026, 5, 10), end=D(2026, 5, 20), types=["web"], levels=["daily"],
                       scopes=["generativeAi"], features=["ai", "branded"])
    ai = [u for u in units if u.feature == "ai"][0]
    br = [u for u in units if u.feature == "branded"][0]
    assert ai.start == D(2026, 5, 18) and br.start == D(2026, 5, 10)


def test_discover_always_api():  # F-3.AC-6
    c = config.parse({"gcp": {"project": "p", "location": "US"}, "properties": [{"site_url": "sc-domain:x.com"}],
                      "types": {"enabled": ["web", "discover"]}})
    assert overall_source(c, "discover", D(2026, 6, 1)) == "api"
    with pytest.raises(config.ConfigError):
        config.parse({"gcp": {"project": "p", "location": "US"}, "properties": [{"site_url": "sc-domain:x.com"}],
                      "types": {"export": {"discover": {"search_type": "DISCOVER"}}}})


def test_source_switch_by_date():  # F-3.AC-5
    c = config.parse({"gcp": {"project": "p", "location": "US"}, "properties": [{"site_url": "sc-domain:x.com"}],
                      "types": {"enabled": ["web", "webMultimodal"],
                                "export": {"web": {"search_type": "WEB"},
                                           "webMultimodal": {"search_type": "WEB_MULTIMODAL",
                                                             "since": D(2026, 6, 5)}}}})
    units = plan_units(c, start=D(2026, 6, 1), end=D(2026, 6, 10), types=["webMultimodal"], levels=["daily"],
                       scopes=["overall"], features=["ai"])
    assert [(u.source, u.start, u.end) for u in units] == [
        ("api", D(2026, 6, 1), D(2026, 6, 4)), ("bulk_export", D(2026, 6, 5), D(2026, 6, 10))]


@pytest.mark.parametrize("new,prior,day,expected", [
    (5, 0, D(2026, 6, 1), ("SUCCESS", True, None)),
    (0, 4, D(2026, 6, 1), ("ERROR", False, "unexpected empty")),  # F-5.AC-5
    (0, 0, D(2026, 6, 9), ("PENDING_FINAL", False, None)),        # F-5.AC-4
    (0, 0, D(2026, 6, 1), ("EMPTY_CONFIRMED", False, None)),
])
def test_decide_status(new, prior, day, expected):
    assert decide_status(new_rows=new, prior_rows=prior, day=day, last_final=D(2026, 6, 10), level="daily",
                         pending_final_days=3, url_row_cap=50000) == expected


def test_truncation_suspected():  # F-2.AC-6
    assert decide_status(new_rows=50000, prior_rows=0, day=D(2026, 6, 1), last_final=D(2026, 6, 10),
                         level="url", pending_final_days=3, url_row_cap=50000)[0] == "TRUNCATION_SUSPECTED"
