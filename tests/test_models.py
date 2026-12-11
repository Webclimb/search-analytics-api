import datetime as dt

import pytest

from gsc_ai_ingest.models import SliceValidationError, validate_response

D = dt.date
W = dict(start=D(2026, 6, 1), end=D(2026, 6, 7), property_domain="genetec.com")


def _resp(keys, clicks=1, impressions=2, **kw):
    return {"rows": [{"keys": keys, "clicks": clicks, "impressions": impressions, **kw}],
            "responseAggregationType": "byPage"}


def test_maps_keys_by_position_and_page_to_url():  # F-2.AC-3
    rows, agg = validate_response(_resp(["2026-06-02", "https://www.genetec.com/x", "USA", "mobile"]),
                                  dimensions=("date", "page", "country", "device"), **W)
    r = rows[0]
    assert (r.data_date, r.url, r.country, r.device) == (D(2026, 6, 2), "https://www.genetec.com/x", "usa", "MOBILE")
    assert agg == "byPage"


def test_float_integral_counts_accepted():  # F-2.AC-4
    rows, _ = validate_response(_resp(["2026-06-02"], clicks=12.0, impressions=30.0), dimensions=("date",), **W)
    assert rows[0].clicks == 12 and isinstance(rows[0].clicks, int)


def test_fractional_count_fails_slice():  # F-2.AC-4
    with pytest.raises(SliceValidationError):
        validate_response(_resp(["2026-06-02"], clicks=12.5), dimensions=("date",), **W)


def test_keys_length_mismatch_fails_slice():  # F-2.AC-3
    with pytest.raises(SliceValidationError):
        validate_response(_resp(["2026-06-02", "usa"]), dimensions=("date",), **W)


def test_date_outside_window_fails():
    with pytest.raises(SliceValidationError):
        validate_response(_resp(["2026-06-09"]), dimensions=("date",), **W)


def test_branded_label():
    rows, _ = validate_response(_resp(["2026-06-02", "BRANDED"], position=3.4),
                                dimensions=("date", "brandedClassification"), **W)
    assert rows[0].branded_classification == "BRANDED" and rows[0].position == 3.4


def test_empty_response_ok():
    rows, agg = validate_response({}, dimensions=("date",), **W)
    assert rows == [] and agg is None
