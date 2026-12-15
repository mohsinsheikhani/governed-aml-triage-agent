"""What the agent may do after a draft. Plain Python, called by the graph's act step and the workflow.

The LLM does not call these. The gateway refuses any request that offers the model a tool (the `no-tools`
guardrail), so the graph chooses the tool from the draft's recommendation, and our code fills in every argument
that matters: the escalation queue is fixed, and the investigator comes from the request.

Every call, allowed or denied, adds one row to agent.tool_calls: the decision log.
They write to the `agent` schema (data/agent.sql). The one change to a `bank` table is an approved close (record_decision).
"""
from psycopg.types.json import Jsonb

from src.services.db import connect

# How much a person is involved before the action takes effect.
TIERS = {
    "add_case_note": "out_of_the_loop",   # runs right away, nobody reviews it
    "escalate_alert": "on_the_loop",      # runs right away, a person reviews it afterwards
    "close_alert": "in_the_loop",         # waits for a person to approve it
}

ESCALATION_QUEUE = "mlro_review"


def _log(conn, tool, alert_id, investigator_id, draft_id, outcome, details):
    conn.execute("INSERT INTO agent.tool_calls (alert_id, draft_id, investigator_id, tool, tier, outcome, details) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                 (alert_id, draft_id, investigator_id, tool, TIERS[tool], outcome, Jsonb(details)))
    return {"tool": tool, "tier": TIERS[tool], "outcome": outcome, "details": details}


def add_case_note(alert_id, investigator_id, text, draft_id):
    """Add a note to the case. Out of the loop: it is written straight away."""
    with connect() as conn:
        note_id = conn.execute("INSERT INTO agent.case_notes (alert_id, draft_id, investigator_id, text) "
                               "VALUES (%s, %s, %s, %s) RETURNING note_id",
                               (alert_id, draft_id, investigator_id, text)).fetchone()[0]
        return _log(conn, "add_case_note", alert_id, investigator_id, draft_id, "done", {"note_id": note_id})


def escalate_alert(alert_id, investigator_id, reason, draft_id, check_assignee=True):
    """Send the alert to the MLRO review queue. On the loop: written straight away, reviewed by the MLRO afterwards.

    Only the investigator the alert is assigned to (bank.alerts.assigned_to) may escalate it.
    Anyone else is denied: nothing goes into agent.escalations, only the denial into agent.tool_calls.
    check_assignee=False is for the workflow's own escalation when a close approval times out.
    """
    with connect() as conn:
        row = conn.execute("SELECT assigned_to FROM bank.alerts WHERE alert_id = %s", (alert_id,)).fetchone()
        assigned_to = row and row[0]
        if check_assignee and investigator_id != assigned_to:
            return _log(conn, "escalate_alert", alert_id, investigator_id, draft_id, "denied",
                        {"reason": f"{investigator_id} is not the assigned investigator ({assigned_to})"})
        escalation_id = conn.execute("INSERT INTO agent.escalations (alert_id, draft_id, investigator_id, target_queue, reason) "
                                     "VALUES (%s, %s, %s, %s, %s) RETURNING escalation_id",
                                     (alert_id, draft_id, investigator_id, ESCALATION_QUEUE, reason)).fetchone()[0]
        return _log(conn, "escalate_alert", alert_id, investigator_id, draft_id, "done",
                    {"escalation_id": escalation_id, "target_queue": ESCALATION_QUEUE})


def close_alert(alert_id, investigator_id, reason, draft_id):
    """Ask for the alert to be closed. In the loop: this does not close anything.

    It records a request in agent.close_requests with status 'pending_approval'. A person with
    can_approve_close then decides it through the workflow (src/workflows/triage.py, record_decision below).
    """
    with connect() as conn:
        request_id = conn.execute("INSERT INTO agent.close_requests (alert_id, draft_id, investigator_id, reason) "
                                  "VALUES (%s, %s, %s, %s) RETURNING request_id",
                                  (alert_id, draft_id, investigator_id, reason)).fetchone()[0]
        return _log(conn, "close_alert", alert_id, investigator_id, draft_id, "pending_approval", {"request_id": request_id})


def record_decision(request, decision):
    """The approver's decision on a close request: status 'approved' or 'rejected', and one tool_calls row.

    An approval also closes the alert in bank.alerts, in the same transaction: the close a person approved happens.
    A rejection leaves the alert as it is.
    Safe to run twice: a request that is no longer pending is left alone and not logged again.
    """
    status = "approved" if decision["decision"] == "approve" else "rejected"
    with connect() as conn:
        updated = conn.execute("UPDATE agent.close_requests SET status = %s, approval_id = %s, approver_id = %s, comment = %s, decided_at = %s "
                               "WHERE request_id = %s AND status = 'pending_approval'",
                               (status, decision["approval_id"], decision["approver_id"], decision["comment"],
                                decision["decided_at"], request["request_id"])).rowcount
        details = {"request_id": request["request_id"], **{k: decision[k] for k in ("approval_id", "approver_id", "comment", "decided_at")}}
        if not updated:
            return {"tool": "close_alert", "tier": TIERS["close_alert"], "outcome": status, "details": details}
        if status == "approved":
            details["alert_status"] = conn.execute("UPDATE bank.alerts SET status = 'closed' WHERE alert_id = %s RETURNING status",
                                                   (request["alert_id"],)).fetchone()[0]
        return _log(conn, "close_alert", request["alert_id"], request["investigator_id"], request["draft_id"],
                    "closed" if status == "approved" else "rejected", details)


def expire_close_request(request):
    """No decision in time: the close request becomes 'expired' and the alert goes to the MLRO queue instead."""
    with connect() as conn:
        conn.execute("UPDATE agent.close_requests SET status = 'expired' WHERE request_id = %s AND status = 'pending_approval'",
                     (request["request_id"],))
        _log(conn, "close_alert", request["alert_id"], request["investigator_id"], request["draft_id"], "expired",
             {"request_id": request["request_id"]})
    return escalate_alert(request["alert_id"], request["investigator_id"], "approval timeout", request["draft_id"], check_assignee=False)


def approvers():
    """Active users who may approve a close (bank.users.can_approve_close)."""
    with connect() as conn:
        return [r[0] for r in conn.execute("SELECT user_id FROM bank.users WHERE can_approve_close AND active ORDER BY 1")]

