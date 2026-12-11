"""Fixed values from SPEC.md v1 and SECURITY_SPEC.md v1. Nothing here is read from input."""

from __future__ import annotations

import datetime as dt
from typing import Final

# --- Feature start dates (SPEC §0, F-6.AC-4) ---------------------------------
AI_START: Final = dt.date(2026, 5, 18)
BRANDED_START: Final = dt.date(2026, 2, 21)

# --- Search Console vocabulary ------------------------------------------------
SEARCH_TYPES: Final = ("web", "webMultimodal", "discover")
SCOPE_OVERALL: Final = "overall"
SCOPE_AI: Final = "generativeAi"
SCOPES: Final = (SCOPE_OVERALL, SCOPE_AI)
LEVELS: Final = ("daily", "site", "url")
FEATURES: Final = ("ai", "branded", "recon")

LEVEL_DIMENSIONS: Final[dict[str, tuple[str, ...]]] = {
    "daily": ("date",),
    "site": ("date", "country", "device"),
    "url": ("date", "page", "country", "device"),
}

# F-2.AC-7: never sent together with scope=generativeAi.
AI_FORBIDDEN_DIMENSIONS: Final = frozenset({"query", "searchAppearance", "hour"})
ALLOWED_DIMENSIONS: Final = frozenset(
    {"date", "page", "country", "device", "query", "brandedClassification"}
)

DATA_STATE_FINAL: Final = "final"
AGGREGATION_AUTO: Final = "auto"
ROW_LIMIT: Final = 25_000  # F-2.AC-1
MAX_STRING_LEN: Final = 2_048  # SP-3
DEVICES: Final = frozenset({"DESKTOP", "MOBILE", "TABLET"})  # SP-3
BRANDED_VALUES: Final = frozenset({"BRANDED", "NON_BRANDED"})  # SP-3

# --- Status values (F-5.AC-4) -------------------------------------------------
SUCCESS: Final = "SUCCESS"
EMPTY_CONFIRMED: Final = "EMPTY_CONFIRMED"
PENDING_FINAL: Final = "PENDING_FINAL"
SKIPPED_INELIGIBLE: Final = "SKIPPED_INELIGIBLE"
TRUNCATION_SUSPECTED: Final = "TRUNCATION_SUSPECTED"
ERROR: Final = "ERROR"

SOURCE_API: Final = "api"
SOURCE_EXPORT: Final = "bulk_export"

# --- Exit codes (F-1.AC-1, F-5.AC-7, SECURITY_SPEC §7) ------------------------
EXIT_OK: Final = 0
EXIT_ERROR: Final = 1
EXIT_PREFLIGHT: Final = 2
EXIT_LOCKED: Final = 3

# --- OAuth scopes (SP-2) ------------------------------------------------------
SCOPE_WEBMASTERS_RO: Final = "https://www.googleapis.com/auth/webmasters.readonly"
SCOPE_WEBMASTERS_RW: Final = "https://www.googleapis.com/auth/webmasters"
SCOPE_BIGQUERY: Final = "https://www.googleapis.com/auth/bigquery"
REQUESTED_SCOPES: Final = (SCOPE_WEBMASTERS_RO, SCOPE_BIGQUERY)

# --- Network allowlist (SECURITY_SPEC §4, SP-1) -------------------------------
ALLOWED_ORIGINS: Final = frozenset(
    {
        ("https", "searchconsole.googleapis.com"),
        ("https", "bigquery.googleapis.com"),
        ("https", "oauth2.googleapis.com"),
        ("http", "metadata.google.internal"),
    }
)
SEARCH_CONSOLE_ROOT: Final = "https://searchconsole.googleapis.com/webmasters/v3"
TOKENINFO_URL: Final = "https://oauth2.googleapis.com/tokeninfo"
BIGQUERY_ENDPOINT: Final = "https://bigquery.googleapis.com"

# --- Filesystem (SECURITY_SPEC §4, SP-9) --------------------------------------
TMP_DIR: Final = "/tmp/gsc-ai"  # nosec B108 - the one declared writable path

# --- BigQuery identifiers (SP-4, SP-5) ----------------------------------------
IDENTIFIER_RE: Final = r"^[A-Za-z0-9_-]+$"

FACT_TABLES: Final = (
    "searchdata_ai_daily",
    "searchdata_ai_site_impression",
    "searchdata_ai_url_impression",
    "searchdata_branded_daily",
    "searchdata_branded_url",
    "searchdata_branded_query",
    "recon_overall_daily",
)
STAGING_PREFIX: Final = "stg_"
STAGING_TABLES: Final = tuple(STAGING_PREFIX + t for t in FACT_TABLES)
CONTROL_TABLES: Final = (
    "searchdata_ai_export_log",
    "capability_probe",
    "url_category_map",
    "branded_regex",
    "run_lock",
)
SEO_AI_TABLES: Final = frozenset(FACT_TABLES + STAGING_TABLES + CONTROL_TABLES)

# Bulk export tables the job may read (SECURITY_SPEC §4).
EXPORT_TABLES: Final = frozenset({"searchdata_site_impression", "searchdata_url_impression"})

LEVEL_TABLE: Final[dict[str, str]] = {
    "daily": "searchdata_ai_daily",
    "site": "searchdata_ai_site_impression",
    "url": "searchdata_ai_url_impression",
}
LOCK_ID: Final = "gsc-ai-ingest"
