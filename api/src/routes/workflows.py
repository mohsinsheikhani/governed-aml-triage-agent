"""The state of an alert's triage workflow."""
from fastapi import APIRouter, Header, HTTPException
from temporalio.service import RPCError, RPCStatusCode

from src.routes.checks import require_alert, require_case_access, require_investigator
from src.services import workflows

router = APIRouter()


@router.get("/alerts/{alert_id}/workflow")
async def workflow_status(alert_id: str, x_investigator_id: str | None = Header(None)) -> dict:
    """The latest triage workflow for the alert: its state, and the decision if there is one.

    Order: 401 no investigator, 404 no such alert, 403 OpenFGA says no, 503 OpenFGA or Temporal unavailable,
    404 no workflow for this alert.
    """
    investigator_id = require_investigator(x_investigator_id)
    await require_alert(alert_id)
    await require_case_access(investigator_id, alert_id)
    handle = (await workflows.client()).get_workflow_handle(workflows.workflow_id(alert_id))
    try:
        status = await handle.query(workflows.STATUS_QUERY)
    except RPCError as e:
        raise HTTPException(404 if e.status == RPCStatusCode.NOT_FOUND else 503, e.message) from None
    return {k: v for k, v in status.items() if k != "triage"}
