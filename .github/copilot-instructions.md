# gsc-ai-ingest — instructions for Copilot agents

- The scope of this job is defined only by `SPEC.md` (features F-1 to F-8) and `SECURITY_SPEC.md`
  (allowlist §4, identities §5, properties SP-1 to SP-11). Read both before changing code.
- Build nothing beyond the specs. A needed capability the specs do not cover is a versioned spec
  amendment first, approved by the owner, then code.
- Keep the enforcement points: all HTTP through `gsc_ai_ingest/http.py`, all BigQuery through
  `gsc_ai_ingest/bq.py`, all file writes through `gsc_ai_ingest/fs.py`, all API responses through
  `gsc_ai_ingest/models.py`. Mark enforcement code with the property it serves (`# SP-n`).
- Authors never edit `tests/security/`; the `security-verifier` agent edits only `tests/security/`
  and `VERIFICATION_REPORT.md`.
- Never log tokens or row content (URLs, queries). Never add API keys or service account keys.
