# The init service: one-shot setup for the local stack (src/main.py).
# Build from the repo root, so the workspace lock file is in the context:
#   docker build -f infra/local/init/Dockerfile -t aml-triage-init .
# data/ and infra/local/openfga/ are copied into /repo, so the image also runs on its own (ECS, see
# infra/aws/services). docker-compose.yml mounts the same folders over them, so local edits apply without a rebuild.
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY infra/local/init/pyproject.toml infra/local/init/
RUN uv sync --frozen --no-dev --package local-init --no-install-project

COPY infra/local/init/src src
COPY data/load.py data/schema.sql data/agent.sql /repo/data/
COPY data/bank /repo/data/bank
COPY infra/local/openfga/seed.py infra/local/openfga/check.py infra/local/openfga/model.json /repo/infra/local/openfga/
RUN useradd --system --uid 10001 app
USER app

CMD ["python", "-m", "src.main"]
