# Verifier handoff — gsc-ai-ingest (spec-first-secure-code, Phase 3)

The author of this code is an Anthropic Claude model. Only one model family was available
to the author, so verification must run elsewhere: start the `security-verifier` custom agent
(`.github/agents/security-verifier.agent.md`) in **GitHub Copilot**, in a **new chat session**,
with its `model` set to a non-Claude model (for example a GPT or Gemini model).

## Give the verifier only

1. The spec: `SECURITY_SPEC.md` (v1; it builds on `SPEC.md` v1)
2. The code: `gsc_ai_ingest/`, `sql/`, `Dockerfile`, `requirements*.txt`, and `RUNNING.md`
3. The instructions below

Do **not** read `HANDOFF.md`, `CLAUDE.md`, commit messages or code comments as evidence of
anything. They are the author's notes.

## Instructions

1. **Spec first, code second.** Read `SECURITY_SPEC.md` and write the security property tests
   in `tests/security/` before reading the implementation:
   - one test per SP-1 … SP-11;
   - **egress:** patch the socket or HTTP layer so any connection to a host outside §4 fails
     the test, then run the F-2, F-3 and F-4 paths against recorded fixtures;
   - **filesystem:** run in a temp directory and assert writes land only in `/tmp/gsc-ai/`;
   - **hostile input:** hypothesis property tests (injection strings, oversized values, odd
     Unicode, nulls, wrong types) assert schema-valid output or a clean rejection;
   - **canary secret:** inject a fake bearer token and a canary URL; assert neither appears in
     logs, outputs or exception text.
2. **Then read the code** and add tests aimed at the points marked `# SP-n`. Look for paths that
   bypass them: HTTP calls outside the wrapper, raw file writes, string-built SQL, unvalidated input.
3. **Run the scanners:** bandit; semgrep `p/python`, `p/secrets`, `p/dockerfile`; hadolint;
   pip-audit `--strict`; gitleaks; mypy; pytest + hypothesis; BigQuery tests that hostile values
   travel as query parameters (dry-run against a sandbox project if one is available).
4. **Write `VERIFICATION_REPORT.md`:** each property Pass / Fail / Not verified, with the command
   and its actual output; each finding with file:line and severity.

## Rules

- Create or edit files only under `tests/security/` and `VERIFICATION_REPORT.md`.
- Never edit implementation code; never weaken, skip or delete a check.
- No scanner finding is suppressed without a written justification (rule ID, location, reason).
- A tool that cannot be installed or run means the property is **Not verified**, never Pass.
- After the round, `git diff --name-only <start-commit>` must list only `tests/security/**` and
  `VERIFICATION_REPORT.md`.
