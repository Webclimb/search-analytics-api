-- gsc-ai-ingest DDL (SPEC.md Appendix A + tables the appendix names but does not define).
-- Applied once by the GCP admin (not by the job). Replace every __PLACEHOLDER_*__ first.
-- Tables marked DRAFT are not in SPEC Appendix A; confirm them in a spec amendment.

CREATE SCHEMA IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai`
  OPTIONS (location = '__PLACEHOLDER_BQ_LOCATION__');

-- ---------------------------------------------------------------- Appendix A
CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_daily` (
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  search_type STRING NOT NULL,           -- web | webMultimodal | discover
  scope STRING NOT NULL,                 -- generativeAi | overall
  source STRING NOT NULL,                -- api | bulk_export
  clicks INT64 NOT NULL, impressions INT64 NOT NULL,
  response_aggregation_type STRING,      -- NULL for bulk_export
  data_state STRING NOT NULL,            -- final
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL,
  PRIMARY KEY (data_date, site_url, search_type, scope, source) NOT ENFORCED
) PARTITION BY data_date CLUSTER BY site_url, search_type, scope;

CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_site_impression` (
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  search_type STRING NOT NULL, scope STRING NOT NULL, source STRING NOT NULL,
  country STRING NOT NULL, device STRING NOT NULL,
  clicks INT64 NOT NULL, impressions INT64 NOT NULL,
  response_aggregation_type STRING, data_state STRING NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL,
  PRIMARY KEY (data_date, site_url, search_type, scope, source, country, device) NOT ENFORCED
) PARTITION BY data_date CLUSTER BY site_url, search_type, scope;

CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_url_impression` (
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  search_type STRING NOT NULL, scope STRING NOT NULL, source STRING NOT NULL,
  url STRING NOT NULL, country STRING NOT NULL, device STRING NOT NULL,
  clicks INT64 NOT NULL, impressions INT64 NOT NULL,
  response_aggregation_type STRING, data_state STRING NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL,
  PRIMARY KEY (data_date, site_url, search_type, scope, source, url, country, device) NOT ENFORCED
) PARTITION BY data_date CLUSTER BY site_url, search_type, url;

CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_branded_daily` (
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  branded_classification STRING NOT NULL,   -- BRANDED | NON_BRANDED
  clicks INT64 NOT NULL, impressions INT64 NOT NULL, position FLOAT64,
  response_aggregation_type STRING, data_state STRING NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL,
  PRIMARY KEY (data_date, site_url, branded_classification) NOT ENFORCED
) PARTITION BY data_date;

CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_branded_url` (
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  url STRING NOT NULL, branded_classification STRING NOT NULL,
  clicks INT64 NOT NULL, impressions INT64 NOT NULL, position FLOAT64,
  response_aggregation_type STRING, data_state STRING NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL,
  PRIMARY KEY (data_date, site_url, url, branded_classification) NOT ENFORCED
) PARTITION BY data_date CLUSTER BY url;

CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.recon_overall_daily` (
  data_date DATE NOT NULL, site_url STRING NOT NULL, search_type STRING NOT NULL,
  clicks INT64 NOT NULL, impressions INT64 NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL
) PARTITION BY data_date;

CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_ai_export_log` (
  run_id STRING NOT NULL, target_table STRING NOT NULL,
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  search_type STRING, scope STRING, source STRING, level STRING,
  status STRING NOT NULL,   -- SUCCESS | EMPTY_CONFIRMED | PENDING_FINAL | SKIPPED_INELIGIBLE | TRUNCATION_SUSPECTED | ERROR
  row_count INT64, page_count INT64,
  prev_clicks INT64, prev_impressions INT64, new_clicks INT64, new_impressions INT64,
  error_code STRING, error_message STRING,   -- message is redacted, no row content
  logged_at TIMESTAMP NOT NULL
) PARTITION BY DATE(logged_at) OPTIONS (partition_expiration_days = 400);

-- ---------------------------------------------------------------- DRAFT (not in Appendix A)
-- F-4.AC-3. site_url added to the SPEC §5 grain so the config's property list works.
CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.searchdata_branded_query` (
  snapshot_date DATE NOT NULL, site_url STRING NOT NULL,
  window_start DATE NOT NULL, window_end DATE NOT NULL,
  query STRING NOT NULL, branded_classification STRING NOT NULL,
  clicks INT64 NOT NULL, impressions INT64 NOT NULL, position FLOAT64,
  response_aggregation_type STRING, data_state STRING NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL,
  PRIMARY KEY (snapshot_date, site_url, query, branded_classification) NOT ENFORCED
) PARTITION BY snapshot_date;

-- F-1.AC-3..7
CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.capability_probe` (
  run_id STRING NOT NULL, probe_id STRING NOT NULL, site_url STRING NOT NULL,
  probe_kind STRING,            -- type_scope | grouping | export | dry_run
  search_type STRING, scope STRING, dimensions STRING,
  http_status INT64, accepted BOOL, row_count INT64,
  first_date DATE, last_date DATE, clicks INT64, impressions INT64,
  bytes_processed INT64, detail STRING,   -- redacted API message or recommendation
  probed_at TIMESTAMP NOT NULL
) PARTITION BY DATE(probed_at) OPTIONS (partition_expiration_days = 400);

-- F-7.AC-4. Replaced from config.toml at the start of every run.
CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.url_category_map` (
  pattern STRING NOT NULL, category STRING NOT NULL, priority INT64 NOT NULL,
  updated_at TIMESTAMP NOT NULL
);

-- SPEC §5: one row, versioned. Maintained by the SEO/SEM owner, not by the job.
CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.branded_regex` (
  version INT64 NOT NULL, pattern STRING NOT NULL,
  source_doc STRING, valid_from TIMESTAMP NOT NULL
);

-- F-5.AC-7
CREATE TABLE IF NOT EXISTS `__PLACEHOLDER_GCP_PROJECT_ID__.seo_ai.run_lock` (
  lock_id STRING NOT NULL, run_id STRING NOT NULL, acquired_at TIMESTAMP NOT NULL
);
