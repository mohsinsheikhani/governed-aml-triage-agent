"""Checks shared by the routes: who is asking, does the alert exist, may they see it."""
import logging

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool

from src.services import authz, db

log = logging.getLogger("uvicorn.error")


def require_investigator(investigator_id):
    """No header is 401 (who are you?), not FastAPI's 422."""
    if not investigator_id or not investigator_id.strip():
        raise HTTPException(401, "Missing X-Investigator-Id header. Say which investigator is asking, for example U-03.")
    return investigator_id.strip()


async def require_alert(alert_id):
    if not await run_in_threadpool(db.alert_exists, alert_id):
        raise HTTPException(404, f"no alert {alert_id}")


async def require_case_access(investigator_id, alert_id):
    """403 if OpenFGA says no. 503 if OpenFGA cannot answer: fail closed."""
    try:
        allowed = await run_in_threadpool(authz.can_view_case, investigator_id, alert_id)
    except authz.AuthzUnavailable as e:
        log.warning("access check failed for %s on %s: %s", investigator_id, alert_id, e.__cause__)
        raise HTTPException(503, f"{e} No draft was made. Nothing was saved. The alert stays with the investigator.") from None
    if not allowed:
        log.warning("access denied: %s on %s", investigator_id, alert_id)
        raise HTTPException(403, f"{investigator_id} may not view the case folder for {alert_id}.")
