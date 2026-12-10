FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY backend/pyproject.toml ./
COPY backend/src ./src
RUN pip install -e .
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
RUN useradd -r -u 10001 atlas && chown -R atlas /app
USER atlas
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=5 CMD python -c "import urllib.request as u; u.urlopen('http://localhost:8000/api/v1/health/live')"
CMD ["sh", "-c", "alembic upgrade head && uvicorn atlas.api.app:app_factory --factory --host 0.0.0.0 --port 8000"]
