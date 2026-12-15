# Build from the repo root, so the workspace lock file is in the context:
#   docker build -f api/Dockerfile -t aml-triage-api .
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv PATH="/app/.venv/bin:$PATH"

WORKDIR /app
# Dependencies first, so code changes do not reinstall them.
COPY pyproject.toml uv.lock ./
COPY api/pyproject.toml api/
RUN uv sync --frozen --no-dev --package api --no-install-project

COPY api/src src
RUN useradd --system --uid 10001 app
USER app

EXPOSE 8000
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
