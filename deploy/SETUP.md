# One-time GCP setup (GCP admin)

Every `__PLACEHOLDER_*__` must be replaced. Grants follow SECURITY_SPEC §5 exactly;
do not add roles that are not listed there.

```bash
PROJECT=__PLACEHOLDER_GCP_PROJECT_ID__
REGION=__PLACEHOLDER_CLOUD_RUN_REGION__        # same location as the bulk export (F-1.AC-2)
EXPORT_DATASET=searchconsole                   # Q-1: confirm
ALERT_CHANNEL=__PLACEHOLDER_ALERT_CHANNEL_ID__ # Q-4 / A-8: existing Pub/Sub -> Teams / OpsGenie route
```

## 1. Service accounts (no keys are ever created)

```bash
gcloud iam service-accounts create gsc-ai-ingest --project "$PROJECT"
gcloud iam service-accounts create gsc-ai-scheduler --project "$PROJECT"
```

## 2. Schema

Apply `sql/ddl.sql`, then `sql/views.sql`, then `sql/seed_branded_regex.sql` (after replacing
placeholders) with `bq query --use_legacy_sql=false < file`.

## 3. Runtime SA grants (SECURITY_SPEC §5)

```bash
RUNTIME="gsc-ai-ingest@${PROJECT}.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:${RUNTIME}" --role roles/bigquery.jobUser
# Dataset-level grants: dataViewer on the export, dataEditor on seo_ai.
# Use `bq show --format=prettyjson` / `bq update --source` or the console to add:
#   searchconsole: READER  (roles/bigquery.dataViewer) for $RUNTIME
#   seo_ai:        WRITER  (roles/bigquery.dataEditor) for $RUNTIME
```

Search Console (Q-3): a property owner adds `$RUNTIME` as a **Restricted** user on
`sc-domain:genetec.com` in Search Console → Settings → Users and permissions.

## 4. Scheduler SA (SECURITY_SPEC §5)

```bash
SCHED="gsc-ai-scheduler@${PROJECT}.iam.gserviceaccount.com"
gcloud run jobs add-iam-policy-binding gsc-ai-ingest --region "$REGION" \
  --member "serviceAccount:${SCHED}" --role roles/run.invoker
```

PLACEHOLDER(iam): `roles/run.invoker` on the job includes `run.jobs.run`; confirm with Security
whether a custom role holding only `run.jobs.run` is required by SECURITY_SPEC §5.

## 5. Daily trigger (F-6.AC-1)

```bash
gcloud scheduler jobs create http gsc-ai-ingest-daily --location "$REGION" \
  --schedule "0 8 * * *" --time-zone "America/Toronto" \
  --uri "https://run.googleapis.com/v2/projects/${PROJECT}/locations/${REGION}/jobs/gsc-ai-ingest:run" \
  --http-method POST --oauth-service-account-email "$SCHED"
```

## 6. Failure alert (F-6.AC-6)

Create a Cloud Monitoring alert on `run.googleapis.com/job/completed_execution_count`
with `result = failed` for job `gsc-ai-ingest`, notifying `$ALERT_CHANNEL`.
Add a log-based alert on `jsonPayload.alert="G-1"` (F-1.AC-5 WARN).

## 7. Deployer (A-9)

Workload Identity Federation from GitHub Actions to a deployer SA holding
`roles/run.developer` on the job and `roles/iam.serviceAccountUser` on the runtime SA.
PLACEHOLDER(iam): image build/push needs Artifact Registry and Cloud Build permissions that
SECURITY_SPEC §5 does not list; amend the spec or build in CI and push with a narrower role.

## 8. Running ad hoc (owner)

```bash
gcloud run jobs execute gsc-ai-ingest --region "$REGION" --args="--probe"
gcloud run jobs execute gsc-ai-ingest --region "$REGION" --args="--start,2026-05-18,--end,2026-12-10"
```
