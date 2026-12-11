import datetime as dt
import random

import pytest

from gsc_ai_ingest.config import RateLimits
from gsc_ai_ingest.gsc_client import ApiError, RateLimiter, SearchConsoleClient, backoff_delay
from gsc_ai_ingest.models import SliceValidationError

from .conftest import FakeResponse, FakeSession, rows_for

D = dt.date


def _client(responses, sleeps=None):
    sleeps = sleeps if sleeps is not None else []
    session = FakeSession(responses)
    clock = iter(range(0, 10_000_000, 1000)).__next__  # far apart: no rate-limit waits
    c = SearchConsoleClient(session, RateLimits(), clock=clock, sleep=sleeps.append, rng=random.Random(0))
    return c, session, sleeps


def _query(c, **kw):
    args = dict(site_url="sc-domain:genetec.com", property_domain="genetec.com", start=D(2026, 6, 1),
                end=D(2026, 6, 30), dimensions=("date",), search_type="web", scope="generativeAi")
    args.update(kw)
    return c.query_all(**args)


def test_single_short_page():
    c, s, _ = _client([FakeResponse(200, rows_for(["2026-06-01", "2026-06-02"]))])
    res = _query(c)
    assert res.page_count == 1 and len(res.rows) == 2 and res.aggregation_type == "byProperty"
    assert s.calls[0][1].endswith("/sites/sc-domain%3Agenetec.com/searchAnalytics/query")


def test_full_page_then_empty_page():  # F-2.AC-2
    full = rows_for(["2026-06-01"] * 3)
    c, s, _ = _client([FakeResponse(200, full), FakeResponse(200, {"rows": []})])
    res = _query(c, row_limit=3)
    assert res.page_count == 2 and len(res.rows) == 3
    assert [call[2]["startRow"] for call in s.calls] == [0, 3]


def test_retry_on_5xx_then_success():  # F-6.AC-5
    c, _, sleeps = _client([FakeResponse(503, {}), FakeResponse(200, rows_for(["2026-06-01"]))])
    assert len(_query(c).rows) == 1
    assert len(sleeps) == 1 and 0 <= sleeps[0] <= 2


def test_retries_exhausted():
    c, s, sleeps = _client([FakeResponse(500, {})] * 6)
    with pytest.raises(ApiError) as ei:
        _query(c)
    assert ei.value.status == 500 and len(s.calls) == 6 and len(sleeps) == 5


def test_400_not_retried():
    c, s, _ = _client([FakeResponse(400, {"error": {"message": "bad dimension"}})])
    with pytest.raises(ApiError) as ei:
        _query(c)
    assert ei.value.status == 400 and len(s.calls) == 1 and "bad dimension" in ei.value.api_message


def test_load_quota_pause():
    msg = {"error": {"message": "Search Analytics load quota exceeded"}}
    c, _, sleeps = _client([FakeResponse(429, msg), FakeResponse(200, {"rows": []})])
    _query(c)
    assert sleeps == [900.0]


def test_second_page_failure_reports_page_index():  # F-5.AC-6
    c, _, _ = _client([FakeResponse(200, rows_for(["2026-06-01"] * 2))] + [FakeResponse(502, {})] * 6)
    with pytest.raises(ApiError) as ei:
        _query(c, row_limit=2)
    assert ei.value.page_index == 1


def test_invalid_row_fails_request():
    c, _, _ = _client([FakeResponse(200, rows_for(["2026-06-01"], clicks=-1))])
    with pytest.raises(SliceValidationError):
        _query(c)


def test_backoff_bounds():
    rng = random.Random(1)
    for attempt in range(10):
        assert 0 <= backoff_delay(attempt, 2, 64, rng) <= min(64, 2 * 2**attempt)


def test_rate_limiter_spacing():
    t = [0.0]
    slept = []

    def sleep(s):
        slept.append(s)
        t[0] += s

    rl = RateLimiter(60, clock=lambda: t[0], sleep=sleep)
    rl.acquire()
    rl.acquire()
    assert slept == [1.0]
