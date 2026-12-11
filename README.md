# gsc-ai-ingest

Daily Cloud Run Job that adds Google Search Console data the bulk export does not carry —
AI Overviews / AI Mode (`scope: generativeAi`) and Google's branded / non-branded split —
to BigQuery dataset `seo_ai`, beside the existing bulk export, and joins them in views.

**Status: first draft, unreviewed.** Not yet run against Search Console or BigQuery.

| Read | For |
|---|---|
| `SPEC.md` | What it does (F-1 to F-8) |
| `SECURITY_SPEC.md` | What it may touch (SP-1 to SP-11) |
| `HANDOFF.md` | Placeholders to fill, open interpretations, next steps |
| `RUNNING.md` | Install, configure, run |
| `deploy/SETUP.md` | One-time GCP setup |
| `VERIFIER_HANDOFF.md` | Independent security verification (Phase 3) |
