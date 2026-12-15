"""A person decides a close the agent asked for."""
import logging

from fastapi import APIRouter, Header, HTTPException
from temporalio.client import WorkflowUpdateFailedError
from temporalio.service import RPCError, RPCStatusCode

from src.models.schemas import ApprovalRequest
from src.routes.checks import require_alert, require_case_access, require_investigator
from src.services import workflows

router = APIRouter()
log = logging.getLogger("uvicorn.error")

CODES = {workflows.FORBIDDEN: 403, workflows.CONFLICT: 409, workflows.INVALID: 422}


@router.post("/alerts/{alert_id}/approval")
async def approve_close(alert_id: str, body: ApprovalRequest, x_investigator_id: str | None = Header(None)) -> dict:
    """The header is the approver.

    First, as for a triage: 401 no header, 404 no such alert, 403 OpenFGA says the approver cannot view the case,
    503 OpenFGA unavailable. Then the workflow checks: 403 the approver lacks can_approve_close or asked for the close (four eyes),
    409 already decided or no close waiting, 422 decision not approve/reject, 404 no triage for this alert.
    The same approval_id sent again returns the first result and changes nothing.
    """
    approver_id = require_investigator(x_investigator_id)
    await require_alert(alert_id)
    await require_case_access(approver_id, alert_id)   # the approver must be able to see the case
    handle = (await workflows.client()).get_workflow_handle(workflows.workflow_id(alert_id))
    try:
        return await handle.execute_update(workflows.APPROVE_UPDATE,
                                           workflows.approval(body.approval_id, approver_id, body.decision, body.comment),
                                           id=body.approval_id)
    except WorkflowUpdateFailedError as e:
        code = CODES.get(getattr(e.cause, "type", None), 500)
        raise HTTPException(code, getattr(e.cause, "message", str(e))) from None
    except RPCError as e:
        if e.status == RPCStatusCode.NOT_FOUND and "already completed" in e.message:
            raise HTTPException(409, f"The triage for {alert_id} is already decided or finished. Nothing changed.") from None
        if e.status == RPCStatusCode.NOT_FOUND:
            raise HTTPException(404, f"No open triage for {alert_id}: {e.message}") from None
        if e.status == RPCStatusCode.FAILED_PRECONDITION:
            raise HTTPException(409, f"No close is waiting for approval on {alert_id}: {e.message}") from None
        log.warning("Temporal error on approval for %s: %s", alert_id, e)
        raise HTTPException(503, "The workflow service is unavailable. Nothing was decided.") from None
