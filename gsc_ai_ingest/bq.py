"""The only module that talks to BigQuery (SP-4, SP-5).

- Table identifiers come from fixed allowlists in `constants` and from config
  values already checked against `^[A-Za-z0-9_-]+$` (SP-4). They are wrapped
  in `TableRef`, the only thing SQL templates accept for identifiers.
- Every value goes in as a query parameter (SP-4).
- `write()` and `load_rows()` assert that every target is in `seo_ai` (SP-5).
- `read()` refuses statements that modify data or schema.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from google.cloud import bigquery

from .constants import (
    BIGQUERY_ENDPOINT,
    EXPORT_TABLES,
    IDENTIFIER_RE,
    SEO_AI_TABLES,
    STAGING_TABLES,
)

_ID = re.compile(IDENTIFIER_RE)
_WRITE_WORD = re.compile(r"\b(INSERT|DELETE|UPDATE|MERGE|TRUNCATE|CREATE|DROP|ALTER|GRANT|REVOKE|EXPORT|LOAD)\b", re.I)
_WRITE_TARGET = re.compile(
    r"\b(?:INSERT(?:\s+INTO)?|DELETE(?:\s+FROM)?|UPDATE|MERGE(?:\s+INTO)?|TRUNCATE\s+TABLE"
    r"|CREATE(?:\s+OR\s+REPLACE)?\s+(?:TABLE|VIEW)(?:\s+IF\s+NOT\s+EXISTS)?"
    r"|DROP\s+(?:TABLE|VIEW)(?:\s+IF\s+EXISTS)?)\s+`([^`]+)`",
    re.I,
)


_QUOTED = re.compile(r"`[^`]*`|'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|--[^\n]*|#[^\n]*|/\*.*?\*/", re.S)


def _code_only(sql: str) -> str:
    """SQL with identifiers, string literals and comments blanked, for keyword scans."""
    return _QUOTED.sub(" ", sql)


class BigQueryScopeError(RuntimeError):
    """A statement would touch something outside SECURITY_SPEC §4 (SP-4, SP-5)."""


@dataclass(frozen=True)
class TableRef:
    project: str
    dataset: str
    table: str

    def __str__(self) -> str:
        return f"`{self.project}.{self.dataset}.{self.table}`"

    @property
    def path(self) -> str:
        return f"{self.project}.{self.dataset}.{self.table}"


def _check_id(value: str) -> str:
    if not _ID.match(value):
        raise BigQueryScopeError("identifier fails ^[A-Za-z0-9_-]+$")
    return value


def render(template: str, **refs: TableRef) -> str:
    """Fill `{name}` slots in a SQL template with TableRefs only (SP-4)."""
    for key, ref in refs.items():
        if not isinstance(ref, TableRef):
            raise BigQueryScopeError(f"slot {key} must be a TableRef")
    return template.format(**{k: str(v) for k, v in refs.items()})


def _scalar(name: str, value: Any, type_: str | None = None) -> bigquery.ScalarQueryParameter:
    if type_ is None:
        if isinstance(value, bool):
            type_ = "BOOL"
        elif isinstance(value, int):
            type_ = "INT64"
        elif isinstance(value, float):
            type_ = "FLOAT64"
        elif isinstance(value, dt.datetime):
            type_ = "TIMESTAMP"
        elif isinstance(value, dt.date):
            type_ = "DATE"
        else:
            type_ = "STRING"
    return bigquery.ScalarQueryParameter(name, type_, value)


def params(values: Mapping[str, Any]) -> list[Any]:
    """Query parameters from a dict. Lists of strings become ARRAY<STRING>."""
    out: list[Any] = []
    for name, value in values.items():
        if isinstance(value, (list, tuple)):
            out.append(bigquery.ArrayQueryParameter(name, "STRING", list(value)))
        else:
            out.append(_scalar(name, value))
    return out


def struct_array(name: str, rows: Sequence[Mapping[str, Any]], schema: Sequence[tuple[str, str]]) -> Any:
    """ARRAY<STRUCT> parameter for batched DML inserts (SP-4)."""
    structs = [
        bigquery.StructQueryParameter(None, *[_scalar(col, row.get(col), typ) for col, typ in schema])
        for row in rows
    ]
    return bigquery.ArrayQueryParameter(name, "STRUCT", structs)


class BigQueryGateway:
    def __init__(
        self,
        *,
        project: str,
        location: str,
        target_dataset: str,
        export_dataset: str,
        credentials: Any = None,
        http_session: Any = None,
        client: bigquery.Client | None = None,
    ) -> None:
        if target_dataset != "seo_ai":  # SP-5
            raise BigQueryScopeError("target dataset must be seo_ai")
        self.project = _check_id(project)
        self.location = location
        self.target_dataset = _check_id(target_dataset)
        self.export_dataset = _check_id(export_dataset)
        self.client = client or bigquery.Client(
            project=project,
            credentials=credentials,
            _http=http_session,  # SP-1: all BigQuery traffic through the allowlisted session
            location=location,
            client_options={"api_endpoint": BIGQUERY_ENDPOINT},
        )

    # ------------------------------------------------------------ identifiers
    def target(self, table: str) -> TableRef:
        if table not in SEO_AI_TABLES:
            raise BigQueryScopeError(f"table not in seo_ai allowlist: {table}")
        return TableRef(self.project, self.target_dataset, _check_id(table))

    def export(self, table: str) -> TableRef:
        if table not in EXPORT_TABLES:
            raise BigQueryScopeError(f"table not in export allowlist: {table}")
        return TableRef(self.project, self.export_dataset, _check_id(table))

    def export_columns_view(self) -> TableRef:
        return TableRef(self.project, self.export_dataset, "INFORMATION_SCHEMA.COLUMNS")

    def _assert_targets(self, sql: str) -> None:
        """SP-5: every write keyword must name a backticked table in seo_ai's allowlist."""
        words = len(_WRITE_WORD.findall(_code_only(sql)))
        targets = _WRITE_TARGET.findall(sql)
        if words != len(targets):
            raise BigQueryScopeError("write statement with an unrecognized target")
        for path in targets:
            parts = path.split(".")
            if len(parts) != 3 or parts[0] != self.project or parts[1] != self.target_dataset:
                raise BigQueryScopeError("write target outside seo_ai")
            if parts[2] not in SEO_AI_TABLES:
                raise BigQueryScopeError("write target not in seo_ai allowlist")

    # ------------------------------------------------------------ jobs
    def _config(self, values: Mapping[str, Any] | None, extra: Sequence[Any] = (), dry_run: bool = False) -> Any:
        return bigquery.QueryJobConfig(
            query_parameters=[*params(values or {}), *extra],
            dry_run=dry_run,
            use_query_cache=not dry_run,
        )

    def read(self, sql: str, values: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        if _WRITE_WORD.search(_code_only(sql)):
            raise BigQueryScopeError("read() got a modifying statement")
        job = self.client.query(sql, job_config=self._config(values), location=self.location)
        return [dict(row.items()) for row in job.result()]

    def write(self, sql: str, values: Mapping[str, Any] | None = None, extra_params: Sequence[Any] = ()) -> None:
        """Run DML/DDL/transaction scripts against seo_ai only (SP-5). Returns after COMMIT."""
        self._assert_targets(sql)
        job = self.client.query(sql, job_config=self._config(values, extra_params), location=self.location)
        job.result()

    def dry_run_bytes(self, sql: str, values: Mapping[str, Any] | None = None) -> int:
        if _WRITE_WORD.search(_code_only(sql)):
            raise BigQueryScopeError("dry run accepts reads only")
        job = self.client.query(sql, job_config=self._config(values, dry_run=True), location=self.location)
        return int(job.total_bytes_processed or 0)

    def load_rows(self, table: str, rows: Sequence[Mapping[str, Any]]) -> None:
        """Append JSON rows to a seo_ai staging table (SP-5). Schema comes from the existing table."""
        if table not in STAGING_TABLES:
            raise BigQueryScopeError("load target must be a staging table")
        ref = self.target(table)
        cfg = bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
        )
        job = self.client.load_table_from_json([dict(r) for r in rows], ref.path, job_config=cfg, location=self.location)
        job.result()

    def dataset_location(self, dataset: str) -> str:
        ds = self.client.get_dataset(f"{self.project}.{_check_id(dataset)}")
        return str(ds.location)
