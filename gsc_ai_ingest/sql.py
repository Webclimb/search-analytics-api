"""SQL templates. Identifiers are `{slots}` filled only with `bq.TableRef` (SP-4);
column lists come from the constant table specs below; every value is an `@param`.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TableSpec:
    columns: tuple[str, ...]
    key: tuple[str, ...]  # slice key; first entry is the date column

    @property
    def date_col(self) -> str:
        return self.key[0]


_META = ("response_aggregation_type", "data_state", "run_id", "imported_at")
_AI_KEY = ("data_date", "site_url", "search_type", "scope", "source")

TABLE_SPECS: dict[str, TableSpec] = {
    "searchdata_ai_daily": TableSpec(_AI_KEY + ("clicks", "impressions") + _META, _AI_KEY),
    "searchdata_ai_site_impression": TableSpec(
        _AI_KEY + ("country", "device", "clicks", "impressions") + _META, _AI_KEY
    ),
    "searchdata_ai_url_impression": TableSpec(
        _AI_KEY + ("url", "country", "device", "clicks", "impressions") + _META, _AI_KEY
    ),
    "searchdata_branded_daily": TableSpec(
        ("data_date", "site_url", "branded_classification", "clicks", "impressions", "position") + _META,
        ("data_date", "site_url"),
    ),
    "searchdata_branded_url": TableSpec(
        ("data_date", "site_url", "url", "branded_classification", "clicks", "impressions", "position") + _META,
        ("data_date", "site_url"),
    ),
    "searchdata_branded_query": TableSpec(
        ("snapshot_date", "site_url", "window_start", "window_end", "query", "branded_classification",
         "clicks", "impressions", "position") + _META,
        ("snapshot_date", "site_url"),
    ),
    "recon_overall_daily": TableSpec(
        ("data_date", "site_url", "search_type", "clicks", "impressions", "run_id", "imported_at"),
        ("data_date", "site_url", "search_type"),
    ),
}


def _pred(key: tuple[str, ...]) -> str:
    return " AND ".join(f"{c} = @{c}" for c in key)


def create_staging() -> str:
    return (
        "CREATE OR REPLACE TABLE {stg} "
        "OPTIONS (expiration_timestamp = TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 1 DAY)) "
        "AS SELECT *, CAST(NULL AS STRING) AS stage_id FROM {target} WHERE FALSE"
    )


def prior_totals(spec: TableSpec) -> str:
    """Existing rows per date for one slice family over a window (F-5.AC-5, F-6.AC-3 deltas)."""
    rest = _pred(spec.key[1:])
    return (
        f"SELECT {spec.date_col} AS d, COUNT(*) AS n, SUM(clicks) AS clicks, SUM(impressions) AS impressions "
        f"FROM {{target}} WHERE {spec.date_col} BETWEEN @start AND @end AND {rest} GROUP BY d"
    )


def staged_totals(spec: TableSpec) -> str:
    return (
        f"SELECT {spec.date_col} AS d, COUNT(*) AS n, SUM(clicks) AS clicks, SUM(impressions) AS impressions "
        "FROM {stg} WHERE stage_id = @stage_id GROUP BY d"
    )


def slice_swap(spec: TableSpec) -> str:
    """F-5.AC-2: one multi-statement transaction: DELETE slice; INSERT staged rows; COMMIT."""
    cols = ", ".join(spec.columns)
    pred = _pred(spec.key)
    return (
        "BEGIN TRANSACTION;\n"
        f"DELETE FROM {{target}} WHERE {pred};\n"
        f"INSERT INTO {{target}} ({cols}) SELECT {cols} FROM {{stg}} WHERE stage_id = @stage_id AND {pred};\n"
        "COMMIT TRANSACTION;"
    )


_EXPORT_HEAD = (
    "INSERT INTO {stg} (data_date, site_url, search_type, scope, source, %s clicks, impressions, "
    "response_aggregation_type, data_state, run_id, imported_at, stage_id)\n"
    "SELECT data_date, @site_url, @search_type, @scope, @source, %s SUM(clicks), SUM(impressions), "
    "CAST(NULL AS STRING), @data_state, @run_id, CURRENT_TIMESTAMP(), @stage_id\n"
)
_EXPORT_WHERE = (
    "WHERE data_date BETWEEN @start AND @end AND site_url = @site_url "
    "AND search_type = @export_search_type\n"
)

# F-3.AC-1: overall rows from the bulk export, anonymized-query rows included.
# F-3.AC-4: country lowercased and device uppercased before write.
EXPORT_AGGREGATE: dict[str, str] = {
    "daily": _EXPORT_HEAD % ("", "") + "FROM {export_site}\n" + _EXPORT_WHERE + "GROUP BY data_date",
    "site": _EXPORT_HEAD % ("country, device,", "LOWER(country), UPPER(device),")
    + "FROM {export_site}\n" + _EXPORT_WHERE + "GROUP BY data_date, LOWER(country), UPPER(device)",
    "url": _EXPORT_HEAD % ("url, country, device,", "url, LOWER(country), UPPER(device),")
    + "FROM {export_url}\n" + _EXPORT_WHERE + "GROUP BY data_date, url, LOWER(country), UPPER(device)",
}


def export_aggregate_select(level: str) -> str:
    """The SELECT part of EXPORT_AGGREGATE, for the F-1.AC-7 dry run."""
    return EXPORT_AGGREGATE[level].split("\n", 1)[1]


LOG_COLUMNS: tuple[tuple[str, str], ...] = (
    ("run_id", "STRING"), ("target_table", "STRING"), ("data_date", "DATE"), ("site_url", "STRING"),
    ("search_type", "STRING"), ("scope", "STRING"), ("source", "STRING"), ("level", "STRING"),
    ("status", "STRING"), ("row_count", "INT64"), ("page_count", "INT64"),
    ("prev_clicks", "INT64"), ("prev_impressions", "INT64"), ("new_clicks", "INT64"), ("new_impressions", "INT64"),
    ("error_code", "STRING"), ("error_message", "STRING"),
)
LOG_INSERT = (
    "INSERT INTO {log} (" + ", ".join(c for c, _ in LOG_COLUMNS) + ", logged_at) "
    "SELECT " + ", ".join(c for c, _ in LOG_COLUMNS) + ", CURRENT_TIMESTAMP() FROM UNNEST(@entries)"
)

PROBE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("run_id", "STRING"), ("probe_id", "STRING"), ("site_url", "STRING"), ("probe_kind", "STRING"),
    ("search_type", "STRING"), ("scope", "STRING"), ("dimensions", "STRING"), ("http_status", "INT64"),
    ("accepted", "BOOL"), ("row_count", "INT64"), ("first_date", "DATE"), ("last_date", "DATE"),
    ("clicks", "INT64"), ("impressions", "INT64"), ("bytes_processed", "INT64"), ("detail", "STRING"),
)
PROBE_INSERT = (
    "INSERT INTO {probe} (" + ", ".join(c for c, _ in PROBE_COLUMNS) + ", probed_at) "
    "SELECT " + ", ".join(c for c, _ in PROBE_COLUMNS) + ", CURRENT_TIMESTAMP() FROM UNNEST(@entries)"
)
PROBE_LATEST = (
    "SELECT accepted, row_count FROM {probe} WHERE probe_id = @probe_id AND site_url = @site_url "
    "ORDER BY probed_at DESC LIMIT 1"
)
PRIOR_SLICE_ROWS = "SELECT COUNT(*) AS n FROM {target} WHERE snapshot_date = @snapshot_date AND site_url = @site_url"

# F-5.AC-7 run lock. Check (read) happens before sites.list; acquire (write) after preflight.
LOCK_CHECK = (
    "SELECT run_id FROM {lock} WHERE lock_id = @lock_id "
    "AND acquired_at > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @ttl_hours HOUR)"
)
LOCK_ACQUIRE = (
    "BEGIN TRANSACTION;\n"
    "SELECT IF(EXISTS(SELECT 1 FROM {lock} WHERE lock_id = @lock_id "
    "AND acquired_at > TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @ttl_hours HOUR)), ERROR('run lock held'), 0);\n"
    "DELETE FROM {lock} WHERE lock_id = @lock_id;\n"
    "INSERT INTO {lock} (lock_id, run_id, acquired_at) VALUES (@lock_id, @run_id, CURRENT_TIMESTAMP());\n"
    "COMMIT TRANSACTION;"
)
LOCK_RELEASE = "DELETE FROM {lock} WHERE lock_id = @lock_id AND run_id = @run_id"

CATEGORY_SYNC = (
    "BEGIN TRANSACTION;\n"
    "DELETE FROM {map} WHERE TRUE;\n"
    "INSERT INTO {map} (pattern, category, priority, updated_at) "
    "SELECT pattern, category, priority, CURRENT_TIMESTAMP() FROM UNNEST(@rows);\n"
    "COMMIT TRANSACTION;"
)

# F-1.AC-5
EXPORT_SEARCH_TYPES = "SELECT DISTINCT search_type FROM {export_site} WHERE data_date >= @since ORDER BY search_type"
EXPORT_AI_COLUMNS = (
    "SELECT table_name, column_name FROM {columns} "
    "WHERE REGEXP_CONTAINS(LOWER(column_name), @pattern) ORDER BY table_name, column_name"
)
AI_COLUMN_PATTERN = r"generative|overview|ai_mode|gen_ai|scope|is_ai"
