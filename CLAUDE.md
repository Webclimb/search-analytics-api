# gsc-ai-ingest

- Scope lives only in `SPEC.md` and `SECURITY_SPEC.md`. Build nothing beyond them; propose a versioned amendment instead.
- Start with `HANDOFF.md`: placeholder inventory, interpretations awaiting confirmation, next steps.
- Workflow: spec-first-secure-code. Authors never edit `tests/security/` (verifier only; see `VERIFIER_HANDOFF.md`).
- Enforcement points: HTTP only via `gsc_ai_ingest/http.py`; BigQuery only via `bq.py`; files only via `fs.py`; API responses only via `models.py`. Mark enforcement code `# SP-n`.
- Never log tokens or row content. No service account keys, ever.
- Checks: `pytest -q`, `ruff check gsc_ai_ingest tests`, `mypy gsc_ai_ingest`, `bandit -r gsc_ai_ingest`, `pip-audit --strict -r requirements.txt`.
