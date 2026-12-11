# gsc-ai-ingest Cloud Run Job image (SPEC §7, SP-8, SP-9).
# Digest of python:3.12-slim looked up 2026-12-11; refresh deliberately, not automatically.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    GSC_AI_CONFIG=/app/config.toml

WORKDIR /app

# SP-8: hash-checked install only.
COPY requirements.txt .
RUN pip install --require-hashes --no-deps -r requirements.txt

# Code and config are owned by root and not writable by the runtime user (SP-9).
COPY gsc_ai_ingest ./gsc_ai_ingest
COPY config.toml ./config.toml
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app

# SP-9: non-root. /tmp/gsc-ai/ is created at runtime by gsc_ai_ingest.fs.
USER 10001
ENTRYPOINT ["python", "-m", "gsc_ai_ingest"]
