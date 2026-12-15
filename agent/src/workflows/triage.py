"""The triage run as a Temporal workflow, with a durable human approval for a close.

write_draft (LLM) -> act (tools) -> if the draft asks to close: wait for approve_close, or time out and escalate

The API starts it by name: workflow TriageWorkflow, ID triage-<alert_id>, query status, update approve_close.
The workflow does no I/O itself. Everything that touches the database or the LLM is an activity
(src/workflows/activities.py), called here by name, so this module imports none of it.
The wait survives restarts of the worker, the API and the Temporal server: Temporal keeps the state.

Kill switch (src/killswitch.py): the pause signal stops the workflow before its next step, in a safe state.
A draft already being written finishes and is saved, but no tool runs and no approval is accepted until resume.
If the gateway refuses the model call (key blocked), the workflow pauses itself and tries the draft again on resume.
"""
import asyncio
from dataclasses import dataclass
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

DEFAULT_APPROVAL_TIMEOUT = 24 * 3600   # the API sends its own CLOSE_APPROVAL_TIMEOUT_SECONDS

# Error types the API maps to HTTP codes: 403, 409 and 422.
FORBIDDEN, CONFLICT, INVALID = "Forbidden", "Conflict", "Invalid"
# Raised by the write_draft activity when the gateway refuses the agent's key.
SWITCHED_OFF = "SwitchedOff"
ONE_TRY = RetryPolicy(maximum_attempts=1)


@dataclass
class TriageInput:
    alert_id: str
    investigator_id: str
    approval_timeout_seconds: int = DEFAULT_APPROVAL_TIMEOUT


@dataclass
class Approval:
    approval_id: str   # the caller's own ID for this decision: sending it again changes nothing
    approver_id: str
    decision: str      # approve or reject
    comment: str = ""


@workflow.defn
class TriageWorkflow:
    def __init__(self):
        self._input = None
        self._state = "drafting"   # -> acting -> waiting_for_approval -> closed / rejected / escalated_timeout, or done
        self._paused = False
        self._pause_reason = None
        self._approvers = set()
        self._saved = None         # the saved draft
        self._triage = None        # the saved draft with the tools' actions
        self._close_request_id = None
        self._decision = None      # the accepted approval, with decided_at
        self._outcome = None       # what record_decision returned

    @workflow.run
    async def run(self, input: TriageInput) -> dict:
        self._input = input
        # Loaded once, at the start, so the update validator never reads the database (it must be deterministic).
        self._approvers = set(await workflow.execute_activity(
            "load_approvers", start_to_close_timeout=timedelta(seconds=30)))

        while self._saved is None:
            await self._unless_paused()
            try:   # one LLM call is one call: no automatic retry
                self._saved = await workflow.execute_activity(
                    "write_draft", args=[input.alert_id, input.investigator_id],
                    start_to_close_timeout=timedelta(minutes=10), retry_policy=ONE_TRY)
            except ActivityError as e:
                if getattr(e.cause, "type", None) != SWITCHED_OFF:
                    raise
                self._pause("the gateway refused the model call: kill switch off")   # nothing was saved; retry on resume

        self._state = "acting"
        await self._unless_paused()
        acted = await workflow.execute_activity("act", args=[self._saved],
                                                start_to_close_timeout=timedelta(seconds=60), retry_policy=ONE_TRY)
        self._triage = {**self._saved, **acted}

        close = next((a for a in self._triage["actions"] if a["tool"] == "close_alert"), None)
        if close is None:   # escalated, or the tools were skipped
            self._state = "done"
            return self.status()
        self._close_request_id = close["details"]["request_id"]
        self._state = "waiting_for_approval"
        try:
            await workflow.wait_condition(lambda: self._decision is not None,
                                          timeout=timedelta(seconds=input.approval_timeout_seconds),
                                          timeout_summary="close approval")
        except asyncio.TimeoutError:
            self._state = "expiring"   # no approval accepted from here on
            await self._unless_paused()
            self._outcome = await workflow.execute_activity(
                "expire_close_request", args=[self._request()],
                start_to_close_timeout=timedelta(seconds=60))
            self._state = "escalated_timeout"
        await workflow.wait_condition(workflow.all_handlers_finished)
        return self.status()

    def _pause(self, reason):
        self._paused, self._pause_reason = True, reason

    async def _unless_paused(self):
        await workflow.wait_condition(lambda: not self._paused)

    def _request(self):
        return {"alert_id": self._input.alert_id, "investigator_id": self._input.investigator_id,
                "draft_id": self._saved["draft_id"], "request_id": self._close_request_id}

    @workflow.signal
    def pause(self, reason: str) -> None:
        """Kill switch off: finish the step in progress, start nothing new."""
        self._pause(reason)

    @workflow.signal
    def resume(self) -> None:
        """Kill switch on: carry on from where the workflow stopped."""
        self._paused, self._pause_reason = False, None

    @workflow.update
    async def approve_close(self, approval: Approval) -> dict:
        if self._decision and self._decision["approval_id"] == approval.approval_id:   # sent again
            await workflow.wait_condition(lambda: self._outcome is not None)
            return self._outcome
        self._decision = {**approval.__dict__, "decided_at": workflow.now().isoformat()}
        self._outcome = await workflow.execute_activity(
            "record_decision", args=[self._request(), self._decision],
            start_to_close_timeout=timedelta(seconds=60))
        self._state = "closed" if approval.decision == "approve" else "rejected"
        return self._outcome

    @approve_close.validator
    def check_approval(self, approval: Approval):
        """Rejected updates leave no trace in the workflow history."""
        if self._decision and self._decision["approval_id"] == approval.approval_id:
            return   # the same approval again: the handler returns the first result
        if self._paused:
            raise ApplicationError(f"paused ({self._pause_reason}); decide after the kill switch is back on", type=CONFLICT)
        if approval.decision not in ("approve", "reject"):
            raise ApplicationError(f"decision must be approve or reject, not {approval.decision!r}", type=INVALID)
        if self._decision:
            raise ApplicationError(f"already decided: {self._decision['decision']} by {self._decision['approver_id']}", type=CONFLICT)
        if self._state != "waiting_for_approval":
            raise ApplicationError(f"no close is waiting for approval (state: {self._state})", type=CONFLICT)
        if approval.approver_id not in self._approvers:
            raise ApplicationError(f"{approval.approver_id} may not approve closes", type=FORBIDDEN)
        if approval.approver_id == self._input.investigator_id:
            raise ApplicationError(f"{approval.approver_id} asked for this close, so cannot approve it (four eyes)", type=FORBIDDEN)

    @workflow.query
    def status(self) -> dict:
        return {"state": self._state, "paused": self._paused, "pause_reason": self._pause_reason,
                "alert_id": self._input and self._input.alert_id,
                "investigator_id": self._input and self._input.investigator_id,
                "draft_id": self._saved and self._saved["draft_id"],
                "triage": self._triage, "close_request_id": self._close_request_id,
                "decision": self._decision, "outcome": self._outcome}
