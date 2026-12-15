"""Talk to the triage workflow through Temporal, by name. The API imports no agent code.

The names, the input shape and the error types must match the agent's workflow.
"""
import logging

from fastapi import HTTPException
from temporalio.client import Client

from src.config import Settings

WORKFLOW = "TriageWorkflow"
STATUS_QUERY = "status"
APPROVE_UPDATE = "approve_close"

# Error types the workflow raises when it refuses an approval.
FORBIDDEN, CONFLICT, INVALID = "Forbidden", "Conflict", "Invalid"

log = logging.getLogger("uvicorn.error")
_client = None


def workflow_id(alert_id):
    """One open workflow per alert. Each triage request is a new run under this ID."""
    return f"triage-{alert_id}"


def triage_input(alert_id, investigator_id):
    return {"alert_id": alert_id, "investigator_id": investigator_id,
            "approval_timeout_seconds": Settings.CLOSE_APPROVAL_TIMEOUT_SECONDS}


def approval(approval_id, approver_id, decision, comment):
    return {"approval_id": approval_id, "approver_id": approver_id, "decision": decision, "comment": comment}


async def client():
    """The Temporal client, connected on first use. 503 if Temporal is down: fail closed, nothing starts."""
    global _client
    if _client is None:
        try:
            _client = await Client.connect(Settings.TEMPORAL_ADDRESS, namespace=Settings.TEMPORAL_NAMESPACE)
        except Exception as e:
            log.warning("Temporal unavailable: %s", e)
            raise HTTPException(503, "The workflow service is unavailable. Nothing was started.") from None
    return _client
