# HANDOFF — gsc-ai-ingest first draft

Author's notes for the next agent or engineer. These are **not** evidence for the security
review: the verifier must not use them (see `VERIFIER_HANDOFF.md`).

## Status

| Item | State |
|---|---|
| `SPEC.md` v1, `SECURITY_SPEC.md` v1 | Copied in unchanged. Both still **Draft, not reviewed**. `SECURITY_EVIDENCE.md` must say "Spec not reviewed" unless they are approved first. |
| Code (`gsc_ai_ingest/`) | First draft of F-1 to F-6, written to the specs. Never run against Search Console or BigQuery. |
| SQL (`sql/`) | DDL from Appendix A plus draft tables; F-7 views. Never dry-run. |
| Author's unit tests (`tests/`) | 48 pass (`pytest -q`). ruff and mypy are clean. |
| Scanners run locally | bandit: 2 × B608 (see below). pip-audit `--strict`: no known vulnerabilities. Not yet run: semgrep, gitleaks, hadolint. |
| Security property tests (`tests/security/`) | Not written. They belong to the verifier (Phase 3). |
| Docker image | Not built (no Docker in the authoring environment). |
| CI / deploy workflows | Written, never run. |

## 1. Placeholders to fill

Every placeholder is grep-able: `grep -rn "PLACEHOLDER" --exclude-dir=.venv .`
The job refuses to start (exit 2) while `config.toml` holds any `__PLACEHOLDER`.

| Placeholder | Where | Answered by |
|---|---|---|
| `__PLACEHOLDER_GCP_PROJECT_ID__` | `config.toml`, `sql/*.sql`, `deploy/SETUP.md`, `.github/workflows/deploy.yml` | Q-1 |
| `__PLACEHOLDER_BQ_LOCATION__` | `config.toml`, `sql/ddl.sql` | Q-1 (must equal the bulk export dataset location) |
| `export_dataset = "searchconsole"` (default, not a marker) | `config.toml`, hard-coded in `sql/views.sql` `v_branded_daily` | Q-1 / A-2: confirm the name |
| `site_url = "sc-domain:genetec.com"` (default, not a marker) | `config.toml` | Q-2 / A-1 |
| `__PLACEHOLDER_*_URL_REGEX__` (5 categories) | `config.toml` `[[url_category]]` | A-7: from the existing multilingual URL path classification |
| `__PLACEHOLDER_BRANDED_REGEX_FROM_PROJECT_DOC__` | `sql/seed_branded_regex.sql` | Project doc "Branded Terms – Genetec" |
| `__PLACEHOLDER_CLOUD_RUN_REGION__` | `deploy/SETUP.md`, `deploy.yml` | Q-1 (same location as the export) |
| `__PLACEHOLDER_ARTIFACT_REGISTRY_REPO__`, `__PLACEHOLDER_WIF_PROVIDER__`, `__PLACEHOLDER_DEPLOYER_SA__` | `deploy.yml` | GCP admin, Q-5 |
| `__PLACEHOLDER_ALERT_CHANNEL_ID__` | `deploy/SETUP.md` | Q-4 / A-8 |
| `__PLACEHOLDER_NON_CLAUDE_MODEL_FROM_COPILOT_PICKER__` | `.github/agents/security-verifier.agent.md` | Q-5 |
| `PLACEHOLDER(ci)` | workflows | Pin every GitHub Action to a full commit SHA |
| `PLACEHOLDER(iam)` | `deploy/SETUP.md` | Security: scheduler role and deployer build permissions (see §3) |
| `PLACEHOLDER(F-1)` | `requests_builder.py`, `gsc_client.py` | Confirm with the first `--probe` run (see §2.1, §2.2) |

Also needed outside the repo: Q-3 (who adds the runtime SA as a Restricted user in Search Console).

## 2. Interpretations made where the spec was silent or ambiguous

Confirm each with the owner; those marked **amend** need a spec change before approval.

1. **How "overall" is requested.** The draft omits `scope` for overall and sends `scope: "generativeAi"` for AI. Confirm in F-1.
2. **Load-quota detection** (F-6.AC-5) matches a 429 whose message contains "load" and "quota". Confirm the real error shape.
3. **Startup order (amend wording).** F-1.AC-1 ("sites.list before any other API call"), F-5.AC-7 ("lock held → no API calls") and SECURITY_SPEC §7 ("exit 2 before any write") cannot all hold literally if the lock is a BigQuery write. The draft does: token scope check → read-only lock check (exit 3, no Search Console calls) → `sites.list` → location check → acquire lock (first write). Suggest rewording F-1.AC-1 to "before any other Search Console call".
4. **PENDING_FINAL** = a missing date with `last_final − date < 3` days (the 3 most recent dates). "Within 3 days" could also mean ≤ 3.
5. **Staging tables (amend SP-4 wording).** Fixed names `stg_<table>` in `seo_ai`, recreated each run with `CREATE OR REPLACE … expiration 1 day`, plus a `stage_id` column. They are in the fixed allowlist; the run lock makes fixed names safe. This is the only DDL the job issues.
6. **Schema and views are applied by the GCP admin**, not the job (`sql/`). The job needs no DDL rights beyond staging.
7. **`url_category_map` is replaced from `config.toml` on every run** (one transaction). Empty config → table left unchanged.
8. **Branded gate.** Branded slices run only if the latest `capability_probe` row for G-3 is accepted with rows. If no probe has run yet, they are `SKIPPED_INELIGIBLE` (fail closed). Run `--probe` before the first branded backfill.
9. **New tables (amend Appendix A):** `searchdata_branded_query` (adds `site_url`, `window_start`, `window_end` to the SPEC §5 grain), `capability_probe`, `url_category_map`, `branded_regex`, `run_lock`. Draft DDL is in `sql/ddl.sql`.
10. **Monthly re-pull and branded snapshot** trigger when the run's **UTC** date is the 5th (08:00 Toronto is the same date in UTC). Overlap with the 7-day window means some slices are pulled twice in one run; writes are idempotent.
11. **"Previous 10 days"** for the last final date = UTC today − 10 → UTC today.
12. `--end` after the last final date is rejected (exit 2). `--types` must be enabled in config (F-1.AC-6: enabling is never a flag).
13. **Recon** (F-3.AC-3) runs only when `web` is among the run's types.
14. **Aggregation check in `v_ai_share_daily`:** bulk export rows have NULL `response_aggregation_type`; the view treats them as `byProperty` so `web` AI vs export overall does not always read "check aggregation". Confirm with F-8.
15. **`v_reconciliation`** compares the API recon pull to the job's own export aggregation (overall rows with `source = 'bulk_export'`), so it stays inside `seo_ai`. Its 0.5% tolerance is hard-coded; keep it in step with `thresholds.recon_tolerance_pct`.
16. **`v_extract_coverage`** uses the newest recon date as the last final date.
17. **Category ties** (same priority) are broken by category name.
18. **Probe gate checks** (G-3/G-4/G-5) use the last 28 days, `rowLimit` 10, one page. Query text from G-4 is counted, never stored.
19. **tokeninfo** is called with the token in the POST body (not the URL), so it never lands in a URL log.

## 3. Items for the security review

- **SP-9, read-only root filesystem.** Cloud Run has no read-only-rootfs setting. The draft runs as UID 10001 with code owned by root, and all writes go through `fs.py` into `/tmp/gsc-ai/`. `/tmp` itself stays writable. The spec's "Cloud Run config check" needs rewording, or this becomes a residual risk.
- **Scheduler SA.** SECURITY_SPEC §5 says `run.jobs.run` only; the predefined role is `roles/run.invoker`. A custom role may be needed.
- **Deployer.** Building and pushing the image needs Artifact Registry / Cloud Build permissions that §5 does not list.
- **Views reading the bulk export.** `v_branded_daily` reads `searchconsole.searchdata_site_impression`. Analysts with only Data Viewer on `seo_ai` need it set up as an authorized view on the export dataset.
- **Branded regex** is used in views as a column value in `REGEXP_CONTAINS`, not as a query parameter (§3 wording); views cannot take parameters. It is never concatenated into SQL.
- **bandit B608** at `gsc_ai_ingest/sql.py:67` and `:74` (also ruff S608 on lines 84, 126, 137): f-strings that insert constant column names from `TABLE_SPECS`, never input. Left unsuppressed for the verifier to judge.
- **google-auth extras.** Credentials are built directly with `compute_engine.Credentials`, so the metadata IP `169.254.169.254` (not in §4) is never pinged. If someone enables google-auth's Regional Access Boundary lookup by environment variable, it would call an IAM host outside §4 and the wrapper would block it (fail closed).
- **URL category patterns** are validated with Python `re`; BigQuery uses RE2. A pattern valid in one may fail in the other.

## 4. Not done / next steps

1. Owner and Genetec Security review `SPEC.md` and `SECURITY_SPEC.md`, including the amendments in §2 (items 3, 5, 9) and §3.
2. Answer Q-1 to Q-5; fill the placeholders in §1.
3. GCP admin follows `deploy/SETUP.md`: SAs, grants, `sql/ddl.sql`, `sql/views.sql`, regex seed, Restricted user, scheduler, alert.
4. Dry-run every statement in `sql/views.sql` and the templates in `gsc_ai_ingest/sql.py` (`bq query --dry_run`). Fix syntax.
5. Build the image; run `--probe`; resolve the `PLACEHOLDER(F-1)` items and the 50,000 per-day cap (F-2.AC-6) from its output.
6. **Phase 3:** run the independent verifier per `VERIFIER_HANDOFF.md` (non-Claude model, fresh context). Fix failures in implementation code only; never edit `tests/security/`.
7. **Phase 4:** build `SECURITY_EVIDENCE.md` from `VERIFICATION_REPORT.md` (traceability matrix, scanner summary, STRIDE threat model, re-run command).
8. Backfill (`--start 2026-02-21 --end <last final>` for branded; `--start 2026-05-18` for AI), then F-8 reconciliation and 14 clean daily runs.

### Performance note

Each slice is its own BigQuery transaction, so a 207-day backfill runs on the order of a thousand
small jobs. That fits the 24 h task limit but is slow; batching dates per transaction would be an
internal change (no spec change), to be weighed against F-5's per-slice atomicity.
