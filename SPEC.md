# SPEC — gsc-ai-ingest (Search Console AI + branded supplement to BigQuery)

**Version:** v1 · **Date:** 2026-12-11 · **Status:** Draft, awaiting approval · **Owner:** Stefan Hyross (SEO & SEM)
**Companion:** `SECURITY_SPEC.md` v1 (builds on this version)

---

## 0. Background: what the current bulk export does not carry

Checked against Google documentation on 2026-12-11. Google extended these features on 2026-11-16, 2026-12-01 and 2026-12-09, so F-1 re-checks them before build.

| Data point | Bulk export | Search Analytics API | Action in v1 |
|---|---|---|---|
| Generative AI (AI Overviews + AI Mode) clicks, impressions, CTR — by date, page, country, device; history from 2026-05-18 | No field or table | `scope: "generativeAi"` for `web`, `webMultimodal`, `discover` (released 2026-12-09) | **Build (F-2)** |
| AI by query, by search appearance, AI position, AIO vs AI Mode split | No | No (`query`/`searchAppearance` grouping returns 400; position omitted) | Not available |
| Google's branded / non-branded classification; history from 2026-02-21 | No | `brandedClassification` dimension (released 2026-11-16; top-level properties with enough volume) | **Build (F-4)** |
| `webMultimodal` (Lens, Circle to Search, image uploads) | Announced for export, no date; not present as of 2026-11-16 | `type: "webMultimodal"` | **Build until the export carries it (F-3.AC-5)** |
| Hourly data (last 10 days), preliminary "fresh" days | No (daily, finalized) | `hour` + `dataState: hourly_all`; `dataState: all` | Non-goal v1 |
| Platform properties (YouTube, Instagram, TikTok, X) | Yes, once enabled in Search Console settings | Yes (`sc-creator-profile:` siteUrl) | Settings change only; no code |
| AI query groups, impression share, property groups (2026-12-01) | No | No (UI only) | Not available; monitor |

Conclusion: keep the bulk export as the system of record for query-level data. Add a small API job for the rows above marked **Build**, landing in a separate dataset and joined to the export through views.

---

## 1. Outcome

The SEO/GEO team needs the share of Google Search clicks and impressions that come from AI Overviews and AI Mode — by date, country, device, page and product category — plus Google's own branded/non-branded split, in BigQuery beside the existing bulk export, without changing that export.

**Done when:** AI history from 2026-05-18 and branded history from 2026-02-21 are loaded; the daily job has run 14 consecutive days with no `ERROR` slices; the 7-day reconciliation (F-8) is recorded; `SECURITY_SPEC.md` is approved by Genetec Security.

## 2. Users and roles

| Role | May do |
|---|---|
| SEO/SEM owner | Edit config, run probes, backfills and reruns, read all tables and views |
| Analysts, Looker Studio data sources | Read views in `seo_ai` (dataset-level BigQuery Data Viewer) |
| Runtime service account `gsc-ai-ingest` | Read Search Console (Restricted user); read bulk export dataset; write `seo_ai` only |
| Scheduler service account `gsc-ai-scheduler` | Execute this Cloud Run job only |
| Search Console property owner | One-time: add the runtime SA as a Restricted user |
| GCP admin | Deploy, IAM, alert policy |

## 3. Features and acceptance criteria

Common terms. **Level**: `daily` = [date]; `site` = [date, country, device]; `url` = [date, page, country, device]. **Slice**: (target table, site_url, data_date, search_type, scope, source). **Last final date**: the latest date returned by an overall, date-only `web` request with `dataState: final` over the previous 10 days.

### F-1 Preflight and capability probe
- **F-1.AC-1** On every start the job calls `sites.list`. If the configured siteUrl is absent or its `permissionLevel` is not one of `siteOwner`, `siteFullUser`, `siteRestrictedUser`, the job exits with code 2 and the message `property not accessible: <siteUrl>`, before any other API call.
- **F-1.AC-2** If the `seo_ai` dataset location differs from the bulk export dataset location, the job exits with code 2 before any write.
- **F-1.AC-3** `--probe` records, for each type in {web, webMultimodal, discover} × scope in {overall, generativeAi}, over 2026-05-18 → last final date, date-only: HTTP status, row count, first and last date, total clicks and impressions. Output: rows in `seo_ai.capability_probe` and `probe_<run_id>.json` in the job log.
- **F-1.AC-4** `--probe` records accepted / rejected (with the 400 message) for: G-3 `brandedClassification` grouping (overall, web); G-4 [`query`, `brandedClassification`] grouping; G-5 `brandedClassification` with `scope: generativeAi`.
- **F-1.AC-5** `--probe` lists distinct `search_type` values in the bulk export since 2026-05-18, and any export column matching `generative|overview|ai_mode|gen_ai|scope|is_ai`. A match raises a WARN alert (gate G-1: export may now carry AI; revisit D-1). Ingestion continues.
- **F-1.AC-6** The probe report recommends enabling `webMultimodal` or `discover` when its AI impressions over the probe range are ≥ `min_type_impressions` (default 1,000). Enabling a type is a config change made by the owner, never automatic.
- **F-1.AC-7** `--probe` dry-runs the bulk export aggregation queries for a 7-day window and reports bytes to be scanned.

### F-2 AI extraction (`scope: generativeAi`)
- **F-2.AC-1** Requests use `dataState: final`, `aggregationType: auto`, `rowLimit: 25000`. `daily` requests the whole window in one call; `site` uses ≤ 7-day chunks; `url` uses one day per request.
- **F-2.AC-2** Pagination increments `startRow` by the rows returned until a page returns < 25,000 rows. A slice of exactly 25,000 rows ends after one further empty page, with `page_count = 2`.
- **F-2.AC-3** Row `keys` are mapped by position to the requested `dimensions`; `page` maps to column `url`. A row whose `keys` length differs from the dimensions length fails the slice.
- **F-2.AC-4** `clicks` and `impressions` must be non-negative and integral (`12.0` → 12 accepted; `12.5` fails the slice). The API's `ctr` is not stored; CTR is recomputed in views from sums.
- **F-2.AC-5** The response's `responseAggregationType` is stored on every row of the slice.
- **F-2.AC-6** A `url` slice that returns ≥ the per-day row cap in Google's Search Analytics guide (50,000; confirm in F-1) is stored with status `TRUNCATION_SUSPECTED`.
- **F-2.AC-7** The request builder never sends `query`, `searchAppearance` or `hour` with `scope: generativeAi` (unit test), unless the probe accepted G-5 and the spec is amended.

### F-3 Overall denominators
- **F-3.AC-1** For an enabled type present in the bulk export on a date, overall rows at all three levels are produced by SQL aggregation of the export (`searchdata_site_impression` for daily and site; `searchdata_url_impression` for url), stamped `source = 'bulk_export'`. Anonymized-query rows are included.
- **F-3.AC-2** For an enabled type absent from the export on a date (`webMultimodal` today), overall rows come from the API using the F-2 request shapes, stamped `source = 'api'`.
- **F-3.AC-3** Each run pulls API overall, date-only, `web`, for the processing window into `seo_ai.recon_overall_daily`. `v_reconciliation` flags any date where bulk export and API differ by > 0.5% in clicks or impressions.
- **F-3.AC-4** Country is lowercased and device uppercased in both sources before write. A test proves an export row and an API row for the same date, url, country and device join.
- **F-3.AC-5** When the export starts carrying `webMultimodal` (new `search_type` value mapped in config), denominators switch to `bulk_export` from that date forward. Earlier API rows are kept.
- **F-3.AC-6** `discover` denominators always come from the API (`source = 'api'`), because the API cannot aggregate Discover by property and export rows would not match the AI rows' aggregation.

### F-4 Branded classification (`scope: overall`, `type: web`)
- **F-4.AC-1** `daily` [date, brandedClassification] in one request for the window; `url` [date, page, brandedClassification] one day per request; dates before 2026-02-21 are rejected, not requested. Average `position` is stored with impressions so it can be re-weighted.
- **F-4.AC-2** If G-3 failed (no rows or 400), F-4 slices are logged `SKIPPED_INELIGIBLE`, nothing is written, and the run does not fail.
- **F-4.AC-3** If G-4 was accepted, `seo_ai.searchdata_branded_query` holds a rolling 28-day [query, brandedClassification] extract refreshed on the 5th of each month, and `v_branded_regex_diff` lists queries where Google's label and the regex from the project doc "Branded Terms – Genetec" disagree, ranked by impressions.
- **F-4.AC-4** `v_branded_daily` shows BRANDED + NON_BRANDED totals beside overall daily totals and the difference. The difference is reported, never forced to zero.

Rationale for F-4.AC-3: the current regex contains terms likely to over-match (`security center`, `portal`, `kiwi`, `5.11`, `genentech`). Google's label gives an independent check and also covers anonymized queries, which regex cannot classify.

### F-5 Slice-atomic load and export log
- **F-5.AC-1** All pages of a slice are staged in a run-scoped staging table. A slice is written only after every page succeeds and validation passes.
- **F-5.AC-2** A write is one BigQuery multi-statement transaction: DELETE rows matching the slice key; INSERT staged rows; COMMIT. Test: writing an AI `web` slice leaves overall rows and other types on the same date unchanged.
- **F-5.AC-3** Running the same slice twice yields the same row count and no duplicates on slice key + dimension keys.
- **F-5.AC-4** Every slice gets one status in `seo_ai.searchdata_ai_export_log`: `SUCCESS`, `EMPTY_CONFIRMED`, `PENDING_FINAL`, `SKIPPED_INELIGIBLE`, `TRUNCATION_SUSPECTED`, `ERROR`. An AI date missing from a successful response is `PENDING_FINAL` if it is within 3 days of the last final date, otherwise `EMPTY_CONFIRMED` (views treat it as 0).
- **F-5.AC-5** An empty successful response never deletes existing rows. If the slice had rows and the new response is empty, status is `ERROR` (`unexpected empty`) and existing rows are kept.
- **F-5.AC-6** A failed second page (5xx after retries) leaves prior data for that slice unchanged and logs `ERROR` with the page index.
- **F-5.AC-7** Single-flight: an execution that finds a run lock younger than 6 hours exits with code 3 and makes no API calls.
- **F-5.AC-8** `SUCCESS` is logged only after COMMIT returns.

### F-6 Scheduling, backfill and rerun
- **F-6.AC-1** Cloud Scheduler triggers the job daily at 08:00 America/Toronto.
- **F-6.AC-2** Each scheduled run processes [last final date − 6, last final date] (Pacific dates) for every enabled feature, type and level.
- **F-6.AC-3** On the 5th of each month the run also re-pulls the full previous calendar month and logs per-slice deltas (old vs new clicks and impressions).
- **F-6.AC-4** CLI flags `--start --end --types --levels --scopes --features` run any subset. Dates before 2026-05-18 (AI) or 2026-02-21 (branded) are rejected with a message.
- **F-6.AC-5** Rate limits: ≤ 60 requests/min for page-level requests, ≤ 300/min otherwise. 429 and 5xx retry up to 5 times, exponential backoff (base 2 s, cap 64 s, full jitter). A load-quota error pauses 15 minutes, per Google's limits guidance. Other 4xx are not retried.
- **F-6.AC-6** The job exits non-zero if any slice ends `ERROR`. A Cloud Monitoring alert on failed executions notifies the configured channel.
- **F-6.AC-7** `v_extract_coverage` lists every candidate (date, type, scope, level) from the feature start date to the last final date with its latest status; never-attempted candidates show `NOT_ATTEMPTED`.

### F-7 Reporting views (dataset `seo_ai`)
- **F-7.AC-1** `v_ai_share_daily` per date, site, type: AI clicks and impressions, overall clicks and impressions, AI CTR, AI click share, AI impression share. Ratios are NULL unless both scopes are `SUCCESS` or `EMPTY_CONFIRMED` and the overall value is > 0. AI > overall sets `quality = 'check counts'`; AI and overall rows with different aggregation types set `quality = 'check aggregation'` and NULL ratios.
- **F-7.AC-2** `v_ai_share_monthly` includes complete months only (every date resolved) and month-over-month change.
- **F-7.AC-3** `v_ai_url` per url and month: AI and overall clicks and impressions (both by page), AI share, category. Page sums are never scaled to site totals.
- **F-7.AC-4** `url_category_map` (pattern, category, priority) seeds access control, video management, ALPR, unified security and digital evidence management. Each URL maps to exactly one category (highest priority wins); unmatched URLs show as `unmapped`.
- **F-7.AC-5** `v_ai_page_coverage` per category and month: distinct pages with AI impressions ÷ distinct pages with overall impressions.
- **F-7.AC-6** `v_branded_daily` (F-4.AC-4) also shows regex-classified totals from the export (non-anonymized queries) and the anonymized remainder.

### F-8 Acceptance reconciliation
- **F-8.AC-1** For a finalized 7-day `web` window, daily AI clicks and impressions in `v_ai_share_daily` match the Search Console → Generative AI report for the same property, type and dates. Any variance is recorded with its cause.
- **F-8.AC-2** For 10 URLs from that report's Pages table, url-level AI sums over the window match the UI or the variance is recorded.
- **F-8.AC-3** Bulk export vs API overall daily `web`: ≤ 0.5% difference on ≥ 95% of dates since 2026-05-18. Otherwise D-3 is revisited before go-live.

## 4. Non-goals (v1)
- Any change to the existing bulk export, its dataset, or the queries and dashboards built on it.
- AI data by query, search appearance or position; an AI Overviews vs AI Mode split (not exposed by Google).
- Hourly (`hour`, `hourly_all`) or preliminary (`dataState: all`) data.
- AI query groups, impression share, property groups (UI only).
- Attributing sessions, form fills, demo requests or revenue to AI.
- GA4 ingestion; joins to DataForSEO / LLM Brand Tracker data (v2 candidate).
- Platform properties in the job (enable their bulk export in Search Console settings; AI for them is a v2 candidate).
- Any write to Search Console (properties, sitemaps, users).
- Dashboards. Looker Studio consumes the views; dashboard work is separate.

## 5. Data

**Inputs:** Search Analytics API responses; bulk export tables `searchdata_site_impression`, `searchdata_url_impression` (read only); `config.toml` (property, types, thresholds, category patterns); branded regex from the project doc, stored in `seo_ai.branded_regex` (one row, versioned).

**Outputs (dataset `seo_ai`, same location as the export):**

| Table | Grain (unique key) | Partition / cluster |
|---|---|---|
| `searchdata_ai_daily` | data_date, site_url, search_type, scope, source | data_date / site_url, search_type, scope |
| `searchdata_ai_site_impression` | + country, device | same |
| `searchdata_ai_url_impression` | + url, country, device | same |
| `searchdata_branded_daily` | data_date, site_url, branded_classification | data_date |
| `searchdata_branded_url` | + url | data_date |
| `searchdata_branded_query` (conditional, F-4.AC-3) | snapshot_date, query, branded_classification | snapshot_date |
| `recon_overall_daily` | data_date, site_url, search_type | data_date |
| `searchdata_ai_export_log` | run_id, slice key | DATE(logged_at) |
| `capability_probe` | run_id, probe_id | DATE(probed_at) |
| `url_category_map`, `branded_regex`, `run_lock` | — | — |

Common columns on fact tables: `clicks INT64`, `impressions INT64`, `response_aggregation_type`, `data_state`, `source`, `run_id`, `imported_at`. Full DDL in Appendix A.

**Retention:** no expiration on fact tables. The API serves 16 months, so AI history from May 2026 stops being re-pullable from about September 2027; these tables become the only copy. Staging tables expire after 1 day; `searchdata_ai_export_log` and `capability_probe` partitions after 400 days.

**Volume:** backfill ≈ 540 API requests for `web` only, ≈ 1,500 with all three types (Appendix B). For the handoff's scope (no branded data) this design needs ≈ 1,200 requests versus 3,726. Steady state ≈ 20 requests/day (`web` only), ≈ 56 with all types. Storage: low MB.

## 6. Integrations

| System | Use | Direction |
|---|---|---|
| Search Console API `searchconsole.googleapis.com` — `sites.list`, `searchanalytics.query` | Probe, extraction | Read |
| BigQuery — bulk export dataset | Denominators, branded regex comparison | Read |
| BigQuery — `seo_ai` dataset | Load, views, log, lock | Read/write |
| Cloud Run Jobs, Cloud Scheduler | Execution, daily trigger | — |
| Cloud Logging / Monitoring | Logs (stdout), failure alert | Write |
| Compute metadata server; `oauth2.googleapis.com` tokeninfo | ADC access tokens; startup scope check | Read |

```mermaid
flowchart LR
  SCH[Cloud Scheduler<br/>08:00 America/Toronto] -->|run.jobs.run| JOB[Cloud Run Job<br/>gsc-ai-ingest]
  JOB -->|webmasters.readonly| GSC[Search Console API]
  EXP[(Bulk export dataset<br/>read only)] -->|SQL aggregate| SEO
  JOB -->|stage → transaction| SEO[(seo_ai dataset)]
  SEO --> V[Views] --> LS[Looker Studio]
  JOB --> LOG[Cloud Logging / alert]
```

## 7. Constraints
- Python 3.12; dependencies pinned with hashes: `google-auth`, `requests`, `google-cloud-bigquery`, `pydantic` v2. Config via standard-library `tomllib`.
- Container runs as non-root from `python:3.12-slim`; one entry point.
- Authentication by ADC on the runtime SA only. No service account keys.
- Cloud Run region and `seo_ai` location match the bulk export dataset location.
- Cost target: BigQuery < US$5/month, checked by F-1.AC-7 dry run.
- Code in the team's GitHub repo; `SPEC.md` and `SECURITY_SPEC.md` at root; `.github/copilot-instructions.md` points to both.

## 8. Assumptions
- A-1 Property is `sc-domain:genetec.com`, confirmed by `sites.list`. v1 runs one property; config accepts a list.
- A-2 Bulk export dataset is `searchconsole`; `seo_ai` is new.
- A-3 Cloud Run Job (24 h task limit, CLI args on execute) rather than Cloud Functions.
- A-4 `web` enabled at launch; `webMultimodal` and `discover` enabled only after the probe meets the threshold.
- A-5 Defaults: reconciliation tolerance 0.5%; `min_type_impressions` 1,000; lock TTL 6 h; revisit window 7 days.
- A-6 Google's `brandedClassification` is the reported branded split; the project regex is used only for comparison.
- A-7 `url_category_map` is seeded from the existing multilingual URL path classification.
- A-8 Failure alerts use the existing Pub/Sub → Teams / OpsGenie route.
- A-9 Deploys run from GitHub Actions with Workload Identity Federation (no stored keys).

## 9. Open questions
- Q-1 GCP project ID, bulk export dataset name and location.
- Q-2 Is `sc-domain:genetec.com` the only property, or are www-only / language URL-prefix properties also needed? (Domain and URL-prefix results are not equivalent and are never compared as such.)
- Q-3 Which property owner adds the runtime SA as a Restricted user?
- Q-4 Alert destination: Teams channel, OpsGenie, or both?
- Q-5 Repository location, and whether a different-family `security-verifier` agent is available in Copilot.

F-1 can be built once Q-1 and Q-3 are answered. Q-2 blocks F-6 scheduling.

## 10. Decision log
| ID | Date | Decision | Reason |
|---|---|---|---|
| D-1 | 2026-12-11 | Keep the bulk export; add an API supplement | Export reference lists no AI, branded or multimodal fields |
| D-2 | 2026-12-11 | Use `scope: generativeAi` in the Search Analytics API | Only programmatic source of the report; GA4 report is the same Search Console data |
| D-3 | 2026-12-11 | Overall denominators from the bulk export for `web` (and `webMultimodal` once exported); API date-only check | Complete page-level coverage, no quota cost, ≈ 1,200 vs 3,726 requests for the handoff's scope. Falls back to API denominators if F-8.AC-3 fails |
| D-4 | 2026-12-11 | Add `brandedClassification` (not in handoff) | Released 2026-11-16; covers anonymized queries; validates the regex |
| D-5 | 2026-12-11 | Gate `webMultimodal` and `discover` on measured volume | Likely low for B2B; avoids empty request load |
| D-6 | 2026-12-11 | Transactional slice swap, never partition replace | Partition replace would erase other types and scopes |
| D-7 | 2026-12-11 | Run lock in BigQuery, not GCS | Keeps the access allowlist to two services |
| D-8 | 2026-12-11 | Defer DataForSEO and GA4 joins to v2 | Smaller first security review |

## 11. Change log
- v1 (2026-12-11): initial draft from review of `Genetec_GSC_AI_Handoff.md`.

---

## Appendix A — DDL (data contract)

Replace `PROJECT`. Primary keys are declared `NOT ENFORCED` for documentation and join optimization; uniqueness is enforced by F-5.

```sql
CREATE SCHEMA IF NOT EXISTS `PROJECT.seo_ai` OPTIONS (location = '<bulk export location>');

CREATE TABLE IF NOT EXISTS `PROJECT.seo_ai.searchdata_ai_daily` (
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

CREATE TABLE IF NOT EXISTS `PROJECT.seo_ai.searchdata_ai_site_impression` (
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  search_type STRING NOT NULL, scope STRING NOT NULL, source STRING NOT NULL,
  country STRING NOT NULL, device STRING NOT NULL,
  clicks INT64 NOT NULL, impressions INT64 NOT NULL,
  response_aggregation_type STRING, data_state STRING NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL,
  PRIMARY KEY (data_date, site_url, search_type, scope, source, country, device) NOT ENFORCED
) PARTITION BY data_date CLUSTER BY site_url, search_type, scope;

CREATE TABLE IF NOT EXISTS `PROJECT.seo_ai.searchdata_ai_url_impression` (
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  search_type STRING NOT NULL, scope STRING NOT NULL, source STRING NOT NULL,
  url STRING NOT NULL, country STRING NOT NULL, device STRING NOT NULL,
  clicks INT64 NOT NULL, impressions INT64 NOT NULL,
  response_aggregation_type STRING, data_state STRING NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL,
  PRIMARY KEY (data_date, site_url, search_type, scope, source, url, country, device) NOT ENFORCED
) PARTITION BY data_date CLUSTER BY site_url, search_type, url;

CREATE TABLE IF NOT EXISTS `PROJECT.seo_ai.searchdata_branded_daily` (
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  branded_classification STRING NOT NULL,   -- BRANDED | NON_BRANDED
  clicks INT64 NOT NULL, impressions INT64 NOT NULL, position FLOAT64,
  response_aggregation_type STRING, data_state STRING NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL,
  PRIMARY KEY (data_date, site_url, branded_classification) NOT ENFORCED
) PARTITION BY data_date;

CREATE TABLE IF NOT EXISTS `PROJECT.seo_ai.searchdata_branded_url` (
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  url STRING NOT NULL, branded_classification STRING NOT NULL,
  clicks INT64 NOT NULL, impressions INT64 NOT NULL, position FLOAT64,
  response_aggregation_type STRING, data_state STRING NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL,
  PRIMARY KEY (data_date, site_url, url, branded_classification) NOT ENFORCED
) PARTITION BY data_date CLUSTER BY url;

CREATE TABLE IF NOT EXISTS `PROJECT.seo_ai.recon_overall_daily` (
  data_date DATE NOT NULL, site_url STRING NOT NULL, search_type STRING NOT NULL,
  clicks INT64 NOT NULL, impressions INT64 NOT NULL,
  run_id STRING NOT NULL, imported_at TIMESTAMP NOT NULL
) PARTITION BY data_date;

CREATE TABLE IF NOT EXISTS `PROJECT.seo_ai.searchdata_ai_export_log` (
  run_id STRING NOT NULL, target_table STRING NOT NULL,
  data_date DATE NOT NULL, site_url STRING NOT NULL,
  search_type STRING, scope STRING, source STRING, level STRING,
  status STRING NOT NULL,   -- SUCCESS | EMPTY_CONFIRMED | PENDING_FINAL | SKIPPED_INELIGIBLE | TRUNCATION_SUSPECTED | ERROR
  row_count INT64, page_count INT64,
  prev_clicks INT64, prev_impressions INT64, new_clicks INT64, new_impressions INT64,
  error_code STRING, error_message STRING,   -- message is redacted, no row content
  logged_at TIMESTAMP NOT NULL
) PARTITION BY DATE(logged_at) OPTIONS (partition_expiration_days = 400);
```

## Appendix B — Request budget

| Item | Requests per type | Notes |
|---|---|---|
| AI daily | 1 | Whole window, ≤ 207 rows |
| AI site | 30 | 7-day chunks over 207 days |
| AI url | 207 | One day per request, plus pagination |
| Overall, `web` | 0 | BigQuery aggregation of the export |
| Overall, `webMultimodal` (until exported) and `discover` | 238 | Same shapes as AI |
| Overall recon (web) | 1 | Date-only |
| Branded daily / url | 1 / 293 | 2026-02-21 → 2026-12-10 |
| Probes | ≈ 10 | Once |

Backfill: `web` only ≈ 543 (238 AI + 1 recon + 294 branded + 10 probes); each of `webMultimodal` and `discover` adds 476 → ≈ 1,495 with all three. Window: 2026-05-18 → 2026-12-10 (207 days).
