"""Start a triage, and read the latest saved one."""
import asyncio
import logging

from fastapi import APIRouter, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from temporalio.client import WorkflowExecutionStatus, WorkflowFailureError
from temporalio.exceptions import WorkflowAlreadyStartedError

from src.config import Settings
from src.models.schemas import Triage
from src.routes.checks import require_alert, require_case_access, require_investigator
from src.services import db, killswitch, workflows

router = APIRouter()
log = logging.getLogger("uvicorn.error")


@router.post("/alerts/{alert_id}/triage", status_code=201)
async def run_triage(alert_id: str, x_investigator_id: str | None = Header(None)) -> Triage:
    """Start the triage workflow and return once the draft and tools are done. A minute or two.

    Order: 401 no investigator, 404 no such alert, 403 OpenFGA says no, 503 OpenFGA or Temporal unavailable,
    503 kill switch off (no workflow is started), 409 a triage for this alert is still open. All before the model is called.
    A close comes back as state waiting_for_approval: the workflow then waits for POST .../approval.
    If the kill switch goes off during the run, the workflow pauses and this answers 503; it carries on when switched on.
    Any other failure answers 502, and the alert stays with the investigator.
    """
    investigator_id = require_investigator(x_investigator_id)
    await require_alert(alert_id)
    await require_case_access(investigator_id, alert_id)
    switched_off = await run_in_threadpool(killswitch.current)
    if switched_off:
        raise HTTPException(503, f"The AI is switched off ({switched_off['reason']}). No triage was started. "
                                 "The alert stays with the investigator.")
    client = await workflows.client()
    try:
        handle = await client.start_workflow(workflows.WORKFLOW, workflows.triage_input(alert_id, investigator_id),
                                             id=workflows.workflow_id(alert_id), task_queue=Settings.TEMPORAL_TASK_QUEUE)
    except WorkflowAlreadyStartedError:
        raise HTTPException(409, f"A triage for {alert_id} is still open (waiting for approval). Decide it first.") from None
    while True:   # the workflow keeps running while it waits for approval, so wait for the triage step only
        if (await handle.describe()).status != WorkflowExecutionStatus.RUNNING:
            status = await _finished(handle, alert_id)
            break
        status = await handle.query(workflows.STATUS_QUERY)
        if status["paused"]:
            saved = (f"Draft {status['draft_id']} is saved; no tool has run." if status["draft_id"] else
                     "No draft is saved yet. A model call already in progress may still finish and be saved, but no tool runs.")
            raise HTTPException(503, f"Paused: {status['pause_reason']}. {saved} Workflow {handle.id} carries on "
                                     "when the kill switch is turned back on.")
        if status["state"] not in ("drafting", "acting"):
            break
        await asyncio.sleep(1)
    return {**status["triage"], "workflow_id": handle.id, "state": status["state"]}


async def _finished(handle, alert_id):
    try:
        return await handle.result()
    except WorkflowFailureError as e:
        cause = e.cause
        while getattr(cause, "cause", None) is not None and getattr(cause, "type", None) is None:
            cause = cause.cause
        log.error("triage workflow failed for %s: %s", alert_id, cause)
        raise HTTPException(502, "The model service did not return a usable draft. Nothing was saved.") from None


@router.get("/alerts/{alert_id}/triage")
async def read_triage(alert_id: str, x_investigator_id: str | None = Header(None)) -> Triage:
    """The latest saved draft and the tool calls made after it. Does not call the LLM.

    Order: 401 no investigator, 404 no such alert, 403 OpenFGA says no, 503 OpenFGA unavailable, 404 no draft yet.
    """
    investigator_id = require_investigator(x_investigator_id)
    await require_alert(alert_id)
    await require_case_access(investigator_id, alert_id)
    result = await run_in_threadpool(db.latest_triage, alert_id)
    if result is None:
        raise HTTPException(404, f"no draft yet for {alert_id}")
    return result
