"""The routes' status codes and messages, with fake OpenFGA, database and Temporal."""
import pytest
from temporalio.client import WorkflowUpdateFailedError
from temporalio.exceptions import ApplicationError, WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from src.services import authz, db, killswitch

U03 = {"X-Investigator-Id": "U-03"}
U04 = {"X-Investigator-Id": "U-04"}
APPROVAL = {"approval_id": "APR-1", "decision": "approve", "comment": "rent proven"}


def test_triage_needs_investigator(api, temporal):
    for headers in ({}, {"X-Investigator-Id": "  "}):
        r = api.post("/alerts/AL-00215/triage", headers=headers)
        assert r.status_code == 401 and "X-Investigator-Id" in r.json()["detail"]
    assert temporal.started == []


def test_triage_unknown_alert(api, temporal):
    r = api.post("/alerts/AL-99999/triage", headers=U03)
    assert r.status_code == 404 and r.json()["detail"] == "no alert AL-99999"
    assert temporal.started == []


def test_triage_denied(api, temporal):
    r = api.post("/alerts/AL-00215/triage", headers={"X-Investigator-Id": "U-01"})
    assert r.status_code == 403 and r.json()["detail"] == "U-01 may not view the case folder for AL-00215."
    assert temporal.started == []


def test_triage_authz_unavailable(api, temporal, monkeypatch):
    def down(user, alert_id):
        raise authz.AuthzUnavailable("The access check service is unavailable (ConnectionError).")
    monkeypatch.setattr(authz, "can_view_case", down)
    r = api.post("/alerts/AL-00215/triage", headers=U03)
    assert r.status_code == 503 and "access check service is unavailable" in r.json()["detail"]
    assert temporal.started == []


def test_authz_fails_closed_without_openfga():
    """The real check, with nothing listening: AuthzUnavailable, never a yes."""
    from src.config import Settings
    old = Settings.OPENFGA_API_URL
    Settings.OPENFGA_API_URL = "http://127.0.0.1:9"
    try:
        with pytest.raises(authz.AuthzUnavailable):
            authz.can_view_case("U-03", "AL-00215")
    finally:
        Settings.OPENFGA_API_URL = old


def test_triage_kill_switch_off(api, temporal, monkeypatch):
    monkeypatch.setattr(killswitch, "current", lambda: {"by": "U-06", "reason": "suspected prompt injection", "at": "x"})
    r = api.post("/alerts/AL-00215/triage", headers=U03)
    assert r.status_code == 503 and "switched off (suspected prompt injection)" in r.json()["detail"]
    assert temporal.started == []


def test_triage_already_started(api, temporal):
    temporal.start_error = WorkflowAlreadyStartedError("triage-AL-00252", "TriageWorkflow")
    r = api.post("/alerts/AL-00252/triage", headers=U03)
    assert r.status_code == 409 and "still open" in r.json()["detail"]


def test_triage_start_shape(api, temporal, monkeypatch):
    """The workflow is started by name, with the agent's TriageInput fields. Stop it at the first query (paused)."""
    async def describe():
        from temporalio.client import WorkflowExecutionStatus
        return type("D", (), {"status": WorkflowExecutionStatus.RUNNING})()
    temporal.handle.describe = describe
    temporal.handle.status = {"paused": True, "pause_reason": "kill switch off by U-06: test", "draft_id": None, "state": "drafting"}
    r = api.post("/alerts/AL-00252/triage", headers=U03)
    assert r.status_code == 503 and r.json()["detail"].startswith("Paused: kill switch off by U-06: test.")
    assert temporal.started == [("TriageWorkflow", {"alert_id": "AL-00252", "investigator_id": "U-03",
                                                    "approval_timeout_seconds": 86400}, "triage-AL-00252", "triage")]


def test_approval_ok(api, temporal):
    r = api.post("/alerts/AL-00252/approval", headers=U04, json=APPROVAL)
    assert r.status_code == 200 and r.json()["outcome"] == "closed"
    assert temporal.handle.updates == [("approve_close", {"approval_id": "APR-1", "approver_id": "U-04",
                                                          "decision": "approve", "comment": "rent proven"}, "APR-1")]


def test_approval_checks_before_workflow(api, temporal):
    assert api.post("/alerts/AL-00252/approval", json=APPROVAL).status_code == 401
    assert api.post("/alerts/AL-99999/approval", headers=U04, json=APPROVAL).status_code == 404
    assert api.post("/alerts/AL-00252/approval", headers={"X-Investigator-Id": "U-08"}, json=APPROVAL).status_code == 403
    assert temporal.handle.updates == []


def update_failed(type, message):
    return WorkflowUpdateFailedError(ApplicationError(message, type=type))


@pytest.mark.parametrize("error, code", [
    (update_failed("Forbidden", "U-03 may not approve closes"), 403),
    (update_failed("Conflict", "already decided: approve by U-04"), 409),
    (update_failed("Invalid", "decision must be approve or reject, not 'maybe'"), 422),
    (RPCError("workflow execution already completed", RPCStatusCode.NOT_FOUND, b""), 409),
    (RPCError("workflow not found", RPCStatusCode.NOT_FOUND, b""), 404),
    (RPCError("no handler", RPCStatusCode.FAILED_PRECONDITION, b""), 409),
    (RPCError("connection refused", RPCStatusCode.UNAVAILABLE, b""), 503),
])
def test_approval_error_mapping(api, temporal, error, code):
    temporal.handle.update_error = error
    r = api.post("/alerts/AL-00252/approval", headers=U04, json=APPROVAL)
    assert r.status_code == code
    if isinstance(error, WorkflowUpdateFailedError):
        assert r.json()["detail"] == error.cause.message


def test_workflow_status(api, temporal):
    temporal.handle.status = {"state": "waiting_for_approval", "paused": False, "triage": {"big": "dict"}}
    r = api.get("/alerts/AL-00252/workflow", headers=U03)
    assert r.status_code == 200 and r.json() == {"state": "waiting_for_approval", "paused": False}
    temporal.handle.query_error = RPCError("not found", RPCStatusCode.NOT_FOUND, b"")
    assert api.get("/alerts/AL-00252/workflow", headers=U03).status_code == 404


DRAFT = {"summary": "s", "evidence_for_concern": [{"statement": "x", "evidence_ids": ["TX-1"]}],
         "evidence_for_ordinary_explanation": [], "missing_information": [], "policy_basis": [],
         "recommendation": "escalate", "rationale": "r"}


def test_read_triage(api, monkeypatch):
    saved = {"draft_id": 8, "alert_id": "AL-00215", "investigator_id": "U-03", "created_at": "2026-12-13T10:00:00+04:00",
             "draft": DRAFT, "unknown_citations": [], "usage": {"model": "m", "input_tokens": 1, "output_tokens": 2},
             "actions": [{"tool": "add_case_note", "tier": "out_of_the_loop", "outcome": "done", "details": {"note_id": 1}}]}
    monkeypatch.setattr(db, "latest_triage", lambda alert_id: saved if alert_id == "AL-00215" else None)
    r = api.get("/alerts/AL-00215/triage", headers=U03)
    assert r.status_code == 200 and r.json()["draft_id"] == 8 and r.json()["actions"][0]["tool"] == "add_case_note"
    r = api.get("/alerts/AL-00252/triage", headers=U03)
    assert r.status_code == 404 and r.json()["detail"] == "no draft yet for AL-00252"
    assert api.get("/alerts/AL-99999/triage", headers=U03).status_code == 404


@pytest.mark.parametrize("path", ["/alerts/AL-00215/triage", "/alerts/AL-00215/workflow"])
def test_reads_check_access(api, temporal, monkeypatch, path):
    monkeypatch.setattr(db, "latest_triage", lambda alert_id: pytest.fail("read before the access check"))
    temporal.handle.query_error = AssertionError("queried before the access check")
    assert api.get(path).status_code == 401
    assert api.get(path, headers={"X-Investigator-Id": "U-01"}).status_code == 403
    assert api.get(path.replace("AL-00215", "AL-99999"), headers=U03).status_code == 404
