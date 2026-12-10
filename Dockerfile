# syntax=docker/dockerfile:1
# Voiceloom container image (FR-21). Not used by start.sh and not built in CI.
# One image, two entry commands:
#   API:    docker run -p 127.0.0.1:7860:7860 -v voiceloom-data:/data voiceloom  (default CMD)
#   Publish on loopback only. Voiceloom has no authentication: the TrustedHost check (VOICELOOM_ALLOWED_HOSTS)
#   only rejects unexpected Host headers, it is not authentication. Put real auth in front before exposing it.
#   Worker: docker run -v voiceloom-data:/data voiceloom python -m voiceloom.worker
# For a GPU host, build on a CUDA base and add a CUDA engine adapter: see docs/gpu-hosting.md.

ARG BASE_IMAGE=python:3.12-slim

FROM node:22-slim AS ui
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM ${BASE_IMAGE} AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    VOICELOOM_DATA=/data \
    VOICELOOM_HOST=0.0.0.0 \
    VOICELOOM_PORT=7860 \
    VOICELOOM_ENGINES=fake
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libsndfile1 curl \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 1000 voiceloom \
    && mkdir -p /data && chown voiceloom:voiceloom /data
WORKDIR /app
COPY pyproject.toml README.md ./
COPY voiceloom/ ./voiceloom/
# The MLX engines extra is macOS-only; a CUDA adapter adds its own packages (see docs/gpu-hosting.md).
ARG EXTRA_PIP=""
# Editable, so the API finds the UI at /app/frontend/dist (voiceloom/api/app.py DEFAULT_DIST).
RUN pip install -e . ${EXTRA_PIP}
COPY --from=ui /src/frontend/dist ./frontend/dist
USER voiceloom
VOLUME ["/data"]
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=3s CMD curl -fsS http://127.0.0.1:7860/api/health || exit 1
CMD ["python", "-m", "voiceloom.api"]
