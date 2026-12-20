# Steward container image: build the dashboard, then serve it with the FastAPI backend.
# Build from the repository root:  docker build -t steward .
# (Docker is not available in every dev environment; the CI workflow builds it when present.)

# ---- stage 1: dashboard bundle -------------------------------------------------
FROM node:20-alpine AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---- stage 2: backend runtime ---------------------------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STEWARD_HOME=/data \
    STEWARD_FRONTEND_DIST=/app/frontend/dist

WORKDIR /app

# Install dependencies first so Docker can cache this layer.
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend/ ./backend/
COPY --from=frontend /app/frontend/dist ./frontend/dist

# Run as an unprivileged user; /data is the writable state volume.
RUN useradd --create-home --uid 10001 steward \
    && mkdir -p /data \
    && chown -R steward:steward /data /app
USER steward

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"]
