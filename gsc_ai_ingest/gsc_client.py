"""Search Console client: `sites.list` and `searchanalytics.query` only (SECURITY_SPEC §2).

Retries and rate limits follow F-6.AC-5. Pagination follows F-2.AC-2.
"""

from __future__ import annotations

import datetime as dt
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import requests

from .config import RateLimits
from .constants import ROW_LIMIT, SEARCH_CONSOLE_ROOT
from .logging_setup import log, redact
from .models import (
    NormalizedRow,
    SitesListResponse,
    SliceValidationError,
    validate_response,
    validate_sites_list,
)
from .requests_builder import build_query_body

LOG = logging.getLogger(__name__)


class ApiError(RuntimeError):
    """Non-retryable or retry-exhausted API failure. Message is redacted (SP-6)."""

    def __init__(self, status: int | None, message: str, page_index: int | None = None) -> None:
        super().__init__(f"HTTP {status}: {redact(message)}")
        self.status = status
        self.api_message = redact(message)
        self.page_index = page_index


class RateLimiter:
    """Minimum spacing between requests (F-6.AC-5)."""

    def __init__(self, per_minute: int, clock: Callable[[], float], sleep: Callable[[float], None]) -> None:
        self._interval = 60.0 / per_minute
        self._clock = clock
        self._sleep = sleep
        self._next = 0.0

    def acquire(self) -> None:
        now = self._clock()
        if now < self._next:
            self._sleep(self._next - now)
            now = self._next
        self._next = now + self._interval


def backoff_delay(attempt: int, base: float, cap: float, rng: random.Random) -> float:
    """Exponential backoff with full jitter: uniform(0, min(cap, base * 2**attempt))."""
    return rng.uniform(0, min(cap, base * (2**attempt)))  # nosec B311 - jitter, not crypto


def _is_load_quota(resp: requests.Response) -> bool:
    # PLACEHOLDER(F-1): confirm the exact error Google returns for the
    # Search Analytics load quota; the draft matches on the error message.
    try:
        msg = str(resp.json().get("error", {}).get("message", "")).lower()
    except ValueError:
        return False
    return resp.status_code == 429 and "load" in msg and "quota" in msg


def _error_message(resp: requests.Response) -> str:
    try:
        return str(resp.json().get("error", {}).get("message", ""))[:500]
    except ValueError:
        return ""


@dataclass
class QueryResult:
    rows: list[NormalizedRow]
    page_count: int
    aggregation_type: str | None
    statuses: list[int] = field(default_factory=list)


class SearchConsoleClient:
    def __init__(
        self,
        session: requests.Session,
        limits: RateLimits,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._session = session
        self._limits = limits
        self._sleep = sleep
        self._rng = rng or random.Random()  # nosec B311
        self._page_limiter = RateLimiter(limits.page_level_per_min, clock, sleep)
        self._other_limiter = RateLimiter(limits.other_per_min, clock, sleep)
        self.request_count = 0

    # ------------------------------------------------------------- transport
    def _call(self, method: str, url: str, *, body: dict[str, Any] | None, page_level: bool) -> Any:
        limiter = self._page_limiter if page_level else self._other_limiter
        attempt = 0
        while True:
            limiter.acquire()
            self.request_count += 1
            try:
                resp = self._session.request(method, url, json=body)
            except (requests.ConnectionError, requests.Timeout) as exc:
                status, retryable, load_quota, msg = None, True, False, type(exc).__name__
            else:
                if resp.status_code == 200:
                    return resp.json()
                status = resp.status_code
                retryable = status == 429 or status >= 500
                load_quota = _is_load_quota(resp)
                msg = _error_message(resp)
            # 401 was already refreshed once by the session (SECURITY_SPEC §7).
            if not retryable or attempt >= self._limits.max_retries:
                raise ApiError(status, msg)
            delay = (
                float(self._limits.load_quota_pause_s)
                if load_quota
                else backoff_delay(attempt, self._limits.backoff_base_s, self._limits.backoff_cap_s, self._rng)
            )
            log(LOG, logging.WARNING, "retrying request", status=status, attempt=attempt + 1, delay_s=round(delay, 1))
            self._sleep(delay)
            attempt += 1

    # ------------------------------------------------------------- methods
    def sites_list(self) -> SitesListResponse:
        return validate_sites_list(self._call("GET", f"{SEARCH_CONSOLE_ROOT}/sites", body=None, page_level=False))

    def query_page(self, site_url: str, body: dict[str, Any]) -> Any:
        url = f"{SEARCH_CONSOLE_ROOT}/sites/{quote(site_url, safe='')}/searchAnalytics/query"
        return self._call("POST", url, body=body, page_level="page" in body.get("dimensions", []))

    def query_all(
        self,
        *,
        site_url: str,
        property_domain: str,
        start: dt.date,
        end: dt.date,
        dimensions: tuple[str, ...],
        search_type: str,
        scope: str,
        row_limit: int = ROW_LIMIT,
        max_pages: int | None = None,
    ) -> QueryResult:
        """All pages of one request, validated (F-2.AC-2, SP-3).

        `startRow` advances by rows returned until a page has fewer than
        `row_limit` rows; a full last page is followed by one empty page.
        Any failure raises, so callers write nothing for the request (F-5.AC-1).
        """
        rows: list[NormalizedRow] = []
        agg: str | None = None
        page_index = 0
        while True:
            body = build_query_body(
                start=start, end=end, dimensions=dimensions, search_type=search_type,
                scope=scope, start_row=len(rows), row_limit=row_limit,
            )
            try:
                payload = self.query_page(site_url, body)
            except ApiError as exc:
                exc.page_index = page_index
                raise
            page_rows, page_agg = validate_response(
                payload, dimensions=dimensions, start=start, end=end, property_domain=property_domain
            )
            if page_index == 0:
                agg = page_agg
            elif page_rows and page_agg != agg:
                raise SliceValidationError("responseAggregationType changed between pages")
            rows.extend(page_rows)
            page_index += 1
            if len(page_rows) < row_limit or (max_pages is not None and page_index >= max_pages):
                return QueryResult(rows=rows, page_count=page_index, aggregation_type=agg)
