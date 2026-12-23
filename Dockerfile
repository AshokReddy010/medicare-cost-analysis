# RxSentinel web app: React front end + FastAPI, serving the de-identified DuckDB built by .github/workflows/serve.yml.
FROM node:22-slim AS web
WORKDIR /web
COPY app/web/package.json app/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY app/web/ ./
RUN npm run build

FROM python:3.15-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    RX_SERVING_DB=/app/data/serving.duckdb RX_WEB_DIST=/app/web
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src/ src/
RUN pip install ".[api]" && useradd --create-home --uid 10001 rx
# The serving database is a public release asset (pseudonymous, small cells suppressed), rebuilt by CI.
ARG RX_DATA_URL=https://github.com/AshokReddy010/medicare-cost-analysis/releases/download/serving-data/serving.duckdb
ADD --chown=rx ${RX_DATA_URL} /app/data/serving.duckdb
COPY --from=web --chown=rx /web/dist /app/web
USER rx
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/api/health')"
CMD ["sh", "-c", "uvicorn rxsentinel.api.app:app --host 0.0.0.0 --port ${PORT:-8000} --workers ${WEB_CONCURRENCY:-1} --proxy-headers"]
