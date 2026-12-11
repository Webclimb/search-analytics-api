from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from gsc_ai_ingest import config


class FakeResponse:
    def __init__(self, status: int, payload: Any) -> None:
        self.status_code = status
        self._payload = payload

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeSession:
    """Returns queued responses; records requests."""

    def __init__(self, responses: list[FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str, Any]] = []

    def request(self, method: str, url: str, json: Any = None, **_: Any) -> FakeResponse:
        self.calls.append((method, url, json))
        return self.responses.pop(0)


def rows_for(dates: list[str], dims: int = 1, clicks: float = 1, impressions: float = 10) -> dict[str, Any]:
    extra = {2: ["usa"], 3: ["usa", "DESKTOP"], 4: ["https://www.genetec.com/a", "usa", "DESKTOP"]}
    return {
        "rows": [{"keys": [d, *extra.get(dims, [])], "clicks": clicks, "impressions": impressions} for d in dates],
        "responseAggregationType": "byProperty",
    }


@pytest.fixture
def cfg() -> config.AppConfig:
    return config.parse({
        "gcp": {"project": "test-project", "location": "US"},
        "properties": [{"site_url": "sc-domain:genetec.com"}],
        "url_category": [{"pattern": "/access-control", "category": "access control", "priority": 50}],
    })


D = dt.date
