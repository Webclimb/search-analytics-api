# SECURITY_SPEC — gsc-ai-ingest

**Version:** v1 · **Date:** 2026-12-11 · **Status:** Draft, awaiting owner approval, then Genetec Security review
**Builds on:** `SPEC.md` v1

## 1. Purpose
As defined in `SPEC.md` v1 (Outcome, F-1 to F-8). Not restated here.

## 2. Security out of scope (added to SPEC non-goals)
The job must never:
- write to, alter, or delete anything in the bulk export dataset;
- write to any BigQuery dataset other than `seo_ai`;
- call any Search Console method other than `sites.list` and `searchanalytics.query`, or request the read-write `webmasters` OAuth scope;
- send data to any host outside the allowlist in §4, including AI/LLM services;
- create, use or store service account keys;
- expose an HTTP endpoint (the job has no inbound network surface).

Coverage: F-1 to F-6 use only the reads and writes in §3–§4. F-7 is SQL views inside `seo_ai`. F-8 is a manual comparison in the Search Console UI by a human.

## 3. Data

| Data | Source | Classification | Trust |
|---|---|---|---|
| Search Analytics API responses (aggregated clicks, impressions, page URLs, country, device, branded label, optional query text) | Google API | Internal | **Untrusted** — schema-validated (SP-3) |
| `sites.list` response | Google API | Internal | Untrusted — validated |
| Bulk export rows | BigQuery, written by Google | Internal | Semi-trusted — typed by BigQuery; values normalized |
| `config.toml` (property, types, thresholds, category patterns) | Repo, reviewed via PR | Internal | Trusted after review; still validated (SP-4) |
| Branded regex | `seo_ai.branded_regex`, from project doc | Internal | Trusted; used only inside `REGEXP_CONTAINS` as a query parameter |
| `seo_ai` tables and views | This job | Internal | — |
| Logs | This job → Cloud Logging | Internal | Counts, IDs, status codes only (SP-6) |

No personal data: Search Console data is aggregated and Google anonymizes rare queries. Query text is stored only in the conditional `searchdata_branded_query` table (F-4.AC-3).

## 4. Access allowlist (anything not listed is forbidden)

| Resource | Access |
|---|---|
| `https://searchconsole.googleapis.com` — `sites.list`, `searchanalytics.query` | Read |
| `https://bigquery.googleapis.com` — jobs and queries in project `PROJECT` | Read/write as below |
| BigQuery dataset `PROJECT.searchconsole` (bulk export) | Read |
| BigQuery dataset `PROJECT.seo_ai` | Read/write |
| `https://oauth2.googleapis.com`, `http://metadata.google.internal` | Token retrieval (ADC) |
| Local filesystem | `/tmp/gsc-ai/` only (probe JSON before logging); nothing else |
| Cloud Logging | stdout/stderr captured by Cloud Run; no direct API use |

## 5. Identities and secrets

| Identity | Stored | Minimum grant |
|---|---|---|
| Runtime SA `gsc-ai-ingest@PROJECT.iam.gserviceaccount.com` | No key; Cloud Run attaches it; tokens from the metadata server | Search Console: **Restricted** user on the property · OAuth scopes: `webmasters.readonly`, `bigquery` · `roles/bigquery.jobUser` on `PROJECT` · `roles/bigquery.dataViewer` on dataset `searchconsole` · `roles/bigquery.dataEditor` on dataset `seo_ai` |
| Scheduler SA `gsc-ai-scheduler@PROJECT.iam.gserviceaccount.com` | No key | Permission to execute this job only (`run.jobs.run` on `gsc-ai-ingest`) |
| Deployer (human, via CI) | Workload Identity Federation from GitHub Actions; no stored key | `roles/run.developer` on the job; `roles/iam.serviceAccountUser` on the runtime SA |

Secrets: none. There are no API keys, passwords or key files. OAuth access tokens exist only in memory.

## 6. Security properties

| ID | Property | Check |
|---|---|---|
| SP-1 | Outbound HTTP goes only to §4 hosts. One HTTP wrapper rejects any other host before connecting. | Test patches the socket layer; any non-allowlisted connection fails the test while F-2/F-3/F-4 paths run against recorded fixtures |
| SP-2 | Least privilege. At startup the job reads its token info and exits (code 2) if the token carries `webmasters` (read-write) or lacks `webmasters.readonly`. | Unit test on the scope check; `gcloud` IAM policy export compared with §5 in CI |
| SP-3 | Every API response is validated at the boundary (pydantic): `keys` length equals requested dimensions; clicks and impressions non-negative integers; dates inside the requested window; `country` matches `^[a-z]{3}$`; `device` in {DESKTOP, MOBILE, TABLET}; `page` is an `http` or `https` URL whose host is the property's domain or a subdomain; `branded_classification` in {BRANDED, NON_BRANDED}; strings ≤ 2,048 chars. A failing row fails the whole slice; nothing is written. | Hypothesis property tests with injection strings, oversized values, nulls, odd Unicode and wrong types: assert clean rejection or schema-valid output |
| SP-4 | All SQL values are passed as query parameters. Table and dataset identifiers come only from config, must match `^[A-Za-z0-9_-]+$`, and must be in a fixed allowlist of `seo_ai` table names. No SQL is built by concatenating input. | semgrep rule for string-built SQL; test that a hostile `url` value (e.g. `'); DROP TABLE x;--`) round-trips as data |
| SP-5 | Writes target only `seo_ai`. DML, DDL and load jobs are issued through one module that asserts the target dataset. | Code test on the module; IAM: runtime SA has no write role on any other dataset |
| SP-6 | Logs and error messages contain no tokens and no row content (no URLs, queries). Exceptions are redacted before logging. | Canary: a fake bearer token and a canary URL are injected; log capture asserts neither appears |
| SP-7 | No `eval`/`exec`, no pickle, no `yaml.load`, no `subprocess` or `shell=True`. Config is read with `tomllib`. | bandit, semgrep `p/python` |
| SP-8 | Dependencies pinned with hashes; no known critical or high CVEs at release. | `pip-audit --strict`; `pip install --require-hashes` in the image build |
| SP-9 | Container runs as non-root, read-only root filesystem except `/tmp/gsc-ai/`. | hadolint; Cloud Run config check; test that writes outside `/tmp/gsc-ai/` raise |
| SP-10 | Data integrity: slices are written atomically and idempotently; an empty or partial response never deletes existing data (SPEC F-5). | Acceptance tests `test_F5_AC2`–`test_F5_AC6` |
| SP-11 | No secrets or keys in the repository. | gitleaks in CI |

Baseline items not applicable: LLM output handling (the job calls no LLM); web authentication, CSRF, output encoding and security headers (no web surface — views are read in Looker Studio under existing BigQuery IAM).

## 7. Failure behaviour (fail closed)
- Property not accessible, wrong token scope, dataset location mismatch → exit code 2 before any write.
- Run lock held → exit code 3, no API calls.
- 401 → refresh token once; then `ERROR`, exit non-zero.
- 429 / 5xx → bounded retry (SPEC F-6.AC-5); then slice `ERROR`, prior data kept.
- 400 → no retry; slice `ERROR` (or `SKIPPED_INELIGIBLE` for documented branded ineligibility).
- Validation failure on any row → slice `ERROR`, nothing written for that slice.
- Unexpected empty response where data existed → `ERROR`, prior data kept.
- Any `ERROR` → job exits non-zero → alert.

## 8. Residual risks
- Google returns top rows only; page-level coverage can be incomplete. Flagged (`TRUNCATION_SUSPECTED`), not prevented.
- Google can reclassify branded queries or revise AI definitions; history in `seo_ai` reflects what was pulled at the time.
- Anyone granted read on `seo_ai` sees internal performance data; access is governed by dataset IAM outside this job.
- A compromised GCP project or deployer identity could alter the job; mitigated by CI-only deploys and branch protection, not by this code.
- The run lock relies on BigQuery transaction conflict detection; a lock left by a crashed run blocks runs for up to 6 hours.
