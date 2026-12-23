# =============================================================================
# Osirion-Backend — Dockerfile multi-stage
# =============================================================================
# API FastAPI + PostgreSQL. Aucune inférence : une seule image, sans GPU ni torch
# (le module facial et le module LPR ont été retirés ; lot 5 du plan de sécurité).
#
# Usage :
#   docker build .
#   docker compose build backend
# =============================================================================

# -----------
# Stage 1 : builder — installation des dépendances Python
# -----------
FROM python:3.12-slim AS builder

ENV DEBIAN_FRONTEND=noninteractive
# Cache pip BuildKit (RUN --mount=type=cache) : reprend après une coupure réseau
# sans tout re-télécharger.
ENV PIP_DISABLE_PIP_VERSION_CHECK=1

# Compilateur : filet de sécurité si une roue binaire manque pour la plateforme.
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build

COPY requirements.txt ./

# pip récent (≥25.1) pour --resume-retries : REPREND un téléchargement coupé en
# plein milieu (indispensable sur connexion lente/instable). Couche cachée.
RUN --mount=type=cache,target=/root/.cache/pip pip install --retries 10 --timeout 120 --upgrade pip

RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --user --retries 10 --timeout 120 --resume-retries 10 -r requirements.txt

# -----------
# Stage 2 : runtime — image finale, sans outils de compilation
# -----------
FROM python:3.12-slim AS runtime

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PATH="/root/.local/bin:$PATH"

LABEL org.opencontainers.image.title="Osirion-Backend" \
      org.opencontainers.image.description="API FastAPI + PostgreSQL pour la surveillance Osirion"

# curl : sonde de santé (HEALTHCHECK ci-dessous et docker-compose.yml).
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Copier les paquets Python installés par le builder
COPY --from=builder /root/.local /root/.local

WORKDIR /app

# Code source uniquement
COPY alembic/         ./alembic/
COPY alembic.ini      .
COPY app/             ./app/
COPY scripts/         ./scripts/

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -sf http://localhost:8000/health || exit 1

CMD ["python", "/app/scripts/entrypoint.py"]
