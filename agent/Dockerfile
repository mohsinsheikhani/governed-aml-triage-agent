# Build from the repo root, so the workspace lock file is in the context:
#   docker build -f agent/Dockerfile -t aml-triage-agent .                                  # the worker (last stage)
#   docker build -f agent/Dockerfile --target runtime --platform linux/arm64 -t ... .       # the AgentCore Runtime agent

# The draft graph for Amazon Bedrock AgentCore Runtime (AWS only), which runs ARM64 containers.
# Built without emulation: uv installs the ARM64 wheels on the build machine, and the ARM64 stage
# only copies files (no RUN step), so an x86 machine can build it.
FROM --platform=$BUILDPLATFORM ghcr.io/astral-sh/uv:0.9 AS build-uv
FROM --platform=$BUILDPLATFORM python:3.14-slim AS runtime-deps
ARG TARGETARCH
COPY --from=build-uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY agent/pyproject.toml agent/
RUN uv sync --frozen --no-dev --package agent --no-install-project \
      --python-platform "$([ "$TARGETARCH" = arm64 ] && echo aarch64 || echo x86_64)-unknown-linux-gnu"

FROM python:3.14-slim AS runtime
ENV PATH="/app/.venv/bin:$PATH"
WORKDIR /app
COPY --from=runtime-deps /app/.venv .venv
COPY agent/src src
USER 10001
# /invocations and /ping on port 8080 (BedrockAgentCoreApp)
EXPOSE 8080
CMD ["python", "-m", "src.runtime"]

# The Temporal worker, the default (last) stage. docker compose builds this one.
FROM python:3.14-slim AS worker

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv PATH="/app/.venv/bin:$PATH"

WORKDIR /app
# Dependencies first, so code changes do not reinstall them.
COPY pyproject.toml uv.lock ./
COPY agent/pyproject.toml agent/
RUN uv sync --frozen --no-dev --package agent --no-install-project

COPY agent/src src
RUN useradd --system --uid 10001 app
USER app

# The kill switch runs from the same image: python -m src.killswitch status
CMD ["python", "-m", "src.worker"]
