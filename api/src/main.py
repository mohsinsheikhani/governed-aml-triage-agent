"""The HTTP API for the triage agent. Run from api/: uv run --env-file ../.env uvicorn src.main:app

The caller sends an alert ID and an X-Investigator-Id header. There is no login yet, so the header is trusted.
Before a run, OpenFGA must say the investigator can view the alert's case folder.
The agent itself runs in a separate worker; the API reaches it only through Temporal.
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from src.routes import alerts, approvals, workflows
from src.services import authz

log = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app):
    """Find the OpenFGA store at startup. If OpenFGA cannot answer yet, start anyway: checks fail closed and retry."""
    try:
        store_id, model_id = authz.store_and_model()
        log.info("OpenFGA store %s, model %s", store_id, model_id)
    except Exception as e:
        log.warning("OpenFGA store not found yet (%s): access checks answer 503 until it is", e)
    yield


app = FastAPI(title="AML alert triage", lifespan=lifespan)
app.include_router(alerts.router)
app.include_router(approvals.router)
app.include_router(workflows.router)
