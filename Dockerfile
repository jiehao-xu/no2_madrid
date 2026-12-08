FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.9 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev

FROM build AS validation
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --group analysis --group dev
COPY tests/ ./tests/
COPY deployment/ ./deployment/
COPY artifacts/models/*.json ./artifacts/models/
COPY scripts/ ./scripts/
CMD ["uv", "run", "--no-sync", "python", "-W", "error", "scripts/run_checks.py"]

FROM python:3.13-slim
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    NO2_API_PROCESSED_DIR=/app/data/processed
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 1000 app && useradd --uid 1000 --gid app --no-create-home app
COPY --from=build /app/.venv /app/.venv
COPY --from=build /app/src /app/src
COPY deployment/ /app/deployment/
RUN mkdir -p /app/data && chown app:app /app/data
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/health', timeout=3)" || exit 1
CMD ["python", "-m", "no2_madrid.delivery.serve"]
