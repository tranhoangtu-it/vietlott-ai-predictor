# syntax=docker/dockerfile:1.7
# Multi-stage image for the Vietlott AI Predictor API + dashboard.
#   docker build -t vietlott-ai .
#   docker run --rm -v vietlott-data:/app/data vietlott-ai python build.py --skip-site   # one-shot data job
#   docker run -d -p 8000:8000 -v vietlott-data:/app/data vietlott-ai                    # server

# Pinned by digest for reproducible, tamper-evident builds (bump deliberately).
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:e697c81897302a4c4333bade000d98038fbb21eb064f8ee1fd42d02ebcd9d337

# ---------------------------------------------------------------------------- builder
FROM ${PYTHON_IMAGE} AS builder
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY requirements.txt .
# CPU-only torch wheel (~10x smaller than the CUDA build), then the pinned runtime deps.
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
 && /opt/venv/bin/pip install -r requirements.txt \
 && find /opt/venv -type d -name "__pycache__" -prune -exec rm -rf {} +

# ---------------------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE} AS runtime
# git is required by the data collector; nothing else is installed.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VIETLOTT_HOST=0.0.0.0 \
    VIETLOTT_PORT=8000 \
    VIETLOTT_DATA_DIR=/app/data \
    VIETLOTT_DIST_DIR=/app/dist \
    VIETLOTT_SOURCE_DIR=/app/cache/vietlott-data \
    VIETLOTT_LOG_FORMAT=json

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
# Application code stays root-owned (read-only for the runtime user).
COPY backend ./backend
COPY frontend ./frontend
COPY build.py ./
RUN mkdir -p data dist cache && chown app:app data dist cache

USER app
EXPOSE 8000
VOLUME ["/app/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"]

# Serve immediately; data is produced by the one-shot build job (see header). /readyz reports 503 until then.
CMD ["python", "-m", "backend.app", "--no-bootstrap"]
