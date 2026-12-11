# RUNNING — gsc-ai-ingest

Facts only. No claims about security here; those come from the verifier's report.

- **Author model family:** Anthropic Claude
- **Spec versions built against:** `SPEC.md` v1 and `SECURITY_SPEC.md` v1, both marked *Draft* (not reviewed) at build time
- **Language / runtime:** Python 3.12
- **Runtime dependencies:** `requirements.txt` (hash-pinned): google-auth, requests, google-cloud-bigquery, pydantic v2, and their transitive dependencies

## Install (local)

```bash
python3.12 -m venv .venv
```

```bash
. .venv/bin/activate && pip install --require-hashes -r requirements.txt && pip install --require-hashes -r requirements-dev.txt
```

## Configure

`config.toml` at the repo root (path overridable with `--config` or env `GSC_AI_CONFIG`).
Values containing `__PLACEHOLDER` make the job exit 2. Example with dummy values:

```toml
[gcp]
project = "example-project"
location = "US"
export_dataset = "searchconsole"
target_dataset = "seo_ai"

[[properties]]
site_url = "sc-domain:example.com"

[types]
enabled = ["web"]

[types.export.web]
search_type = "WEB"

[[url_category]]
pattern = "/access-control"
category = "access control"
priority = 50
```

Credentials: metadata-server credentials of the attached service account only
(`google.auth.compute_engine.Credentials`). The job does not run with user credentials or key files.

## Run

Entry point: `python -m gsc_ai_ingest` (Docker `ENTRYPOINT`).

| Invocation | What it does |
|---|---|
| `python -m gsc_ai_ingest` | Scheduled run: last final date − 6 → last final date; on the 5th also the previous month and the branded query snapshot |
| `python -m gsc_ai_ingest --probe` | Capability probe (F-1.AC-3 to F-1.AC-7) |
| `python -m gsc_ai_ingest --start 2026-05-18 --end 2026-12-10` | Backfill or rerun a window |
| `--types web,webMultimodal,discover` | Subset of config-enabled types |
| `--levels daily,site,url` · `--scopes generativeAi,overall` · `--features ai,branded,recon` | Subsets |

Exit codes: 0 success · 1 any slice `ERROR` or unexpected failure · 2 config, argument, scope or preflight failure · 3 run lock held.

## Tests

```bash
pytest -q
```

Author's functional tests are in `tests/`. `tests/security/` is reserved for the verifier.

## Modules

| Module | Role |
|---|---|
| `gsc_ai_ingest/main.py` | CLI, startup order, lock, orchestration |
| `gsc_ai_ingest/http.py` | The HTTP session wrapper used for all outbound calls |
| `gsc_ai_ingest/auth.py` | Metadata-server credentials, token scope check |
| `gsc_ai_ingest/config.py` | `config.toml` loading and validation |
| `gsc_ai_ingest/gsc_client.py` | `sites.list`, `searchanalytics.query`, retries, rate limits, pagination |
| `gsc_ai_ingest/requests_builder.py` | Request bodies |
| `gsc_ai_ingest/models.py` | Response validation and output row schema |
| `gsc_ai_ingest/bq.py` | All BigQuery calls |
| `gsc_ai_ingest/sql.py` | SQL templates |
| `gsc_ai_ingest/planner.py` | Windows, chunking, work units, slice status |
| `gsc_ai_ingest/pipeline.py` | Staging and per-slice transactions, export log |
| `gsc_ai_ingest/probe.py` | `--probe` |
| `gsc_ai_ingest/fs.py` | File writes |
| `gsc_ai_ingest/logging_setup.py` | JSON logging and redaction |
| `sql/ddl.sql`, `sql/views.sql`, `sql/seed_branded_regex.sql` | Schema, views, regex seed (applied by an admin, not by the job) |
| `Dockerfile` | Cloud Run Job image |
| `.github/workflows/ci.yml` | Tests and scanners |
