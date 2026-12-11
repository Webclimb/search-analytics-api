import datetime as dt

import pytest

from gsc_ai_ingest.requests_builder import RequestShapeError, build_query_body

D = dt.date


def test_ai_body_shape():
    body = build_query_body(start=D(2026, 6, 1), end=D(2026, 6, 7), dimensions=("date",),
                            search_type="web", scope="generativeAi")
    assert body["dataState"] == "final"
    assert body["aggregationType"] == "auto"
    assert body["rowLimit"] == 25000
    assert body["scope"] == "generativeAi"
    assert body["startDate"] == "2026-06-01" and body["endDate"] == "2026-06-07"


def test_overall_omits_scope():
    body = build_query_body(start=D(2026, 6, 1), end=D(2026, 6, 1), dimensions=("date",),
                            search_type="web", scope="overall")
    assert "scope" not in body


@pytest.mark.parametrize("dim", ["query", "searchAppearance", "hour"])
def test_ai_forbidden_dimensions(dim):  # F-2.AC-7
    with pytest.raises(RequestShapeError):
        build_query_body(start=D(2026, 6, 1), end=D(2026, 6, 1), dimensions=("date", dim),
                         search_type="web", scope="generativeAi")


def test_query_allowed_with_overall():
    body = build_query_body(start=D(2026, 6, 1), end=D(2026, 6, 1),
                            dimensions=("query", "brandedClassification"), search_type="web", scope="overall")
    assert body["dimensions"] == ["query", "brandedClassification"]


def test_unknown_type_rejected():
    with pytest.raises(RequestShapeError):
        build_query_body(start=D(2026, 6, 1), end=D(2026, 6, 1), dimensions=("date",),
                         search_type="news", scope="overall")
