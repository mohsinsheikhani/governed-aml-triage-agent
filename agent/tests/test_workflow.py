"""The triage workflow with mocked activities: no LLM, no database, no services. Run from agent/: uv run pytest

Temporal's time-skipping test server jumps over the 24-hour wait, so the timeout test takes seconds.
"""
import asyncio
import uuid

import pytest
from temporalio import activity
from temporalio.client import WorkflowUpdateFailedError, WorkflowUpdateStage
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from src.workflows.triage import Approval, TriageInput, TriageWorkflow

TASK_QUEUE = "triage-test"

calls = []   # what the mocked activities were asked to do
recorded = None   # an asyncio.Event; cleared to hold record_decision open


@activity.defn(name="load_approvers")
async def load_approvers() -> list[str]:
    return ["U-04", "U-05", "U-06", "U-07"]


draft_refusals = 0   # how many times write_draft is refused as switched off before it works


def mock_triage(recommendation):
    @activity.defn(name="write_draft")
    async def write_draft(alert_id: str, investigator_id: str) -> dict:
        global draft_refusals
        calls.append(("write_draft", alert_id))
        if draft_refusals:
            draft_refusals -= 1
            raise ApplicationError("The AI is switched off for this agent.", type="SwitchedOff", non_retryable=True)
        return {"draft_id": 1, "alert_id": alert_id, "draft": {"recommendation": recommendation}}

    @activity.defn(name="act")
    async def act(saved: dict) -> dict:
        calls.append(("act", saved["draft_id"]))
        tool = "close_alert" if recommendation == "close" else "escalate_alert"
        return {"actions": [{"tool": "add_case_note", "details": {}}, {"tool": tool, "details": {"request_id": 7}}],
                "actions_skipped": None}
    return [write_draft, act]


@activity.defn(name="record_decision")
async def record_decision(request: dict, decision: dict) -> dict:
    calls.append(("record_decision", decision["approval_id"]))
    await recorded.wait()
    return {"tool": "close_alert", "outcome": "closed" if decision["decision"] == "approve" else "rejected",
            "details": {**decision, "request_id": request["request_id"]}}


@activity.defn(name="expire_close_request")
async def expire_close_request(request: dict) -> dict:
    calls.append(("expire_close_request", request["request_id"]))
    return {"tool": "escalate_alert", "outcome": "done", "details": {"target_queue": "mlro_review"}}


@pytest.fixture
async def env():
    async with await WorkflowEnvironment.start_time_skipping() as env:
        yield env


async def start(env, recommendation="close", investigator_id="U-03", refusals=0):
    global recorded, draft_refusals
    calls.clear()
    draft_refusals = refusals
    recorded = asyncio.Event()   # one per test: each test has its own event loop
    recorded.set()
    worker = Worker(env.client, task_queue=TASK_QUEUE, workflows=[TriageWorkflow],
                    activities=[load_approvers, *mock_triage(recommendation), record_decision, expire_close_request])
    handle = await env.client.start_workflow(TriageWorkflow.run, TriageInput("AL-00252", investigator_id),
                                             id=f"test-{uuid.uuid4()}", task_queue=TASK_QUEUE)
    return worker, handle


async def wait_for_approval(handle):
    while (await handle.query(TriageWorkflow.status))["state"] != "waiting_for_approval":
        await asyncio.sleep(0.1)


async def refused(handle, approver, decision="approve", approval_id=None):
    with pytest.raises(WorkflowUpdateFailedError) as e:
        await handle.execute_update(TriageWorkflow.approve_close, Approval(approval_id or str(uuid.uuid4()), approver, decision))
    return e.value.cause.type


def decided():
    """The calls after the triage steps: decisions and expiry."""
    return [c for c in calls if c[0] not in ("write_draft", "act")]


async def test_escalate_completes_without_waiting(env):
    worker, handle = await start(env, "escalate")
    async with worker:
        assert (await handle.result())["state"] == "done"
    assert calls == [("write_draft", "AL-00252"), ("act", 1)]


async def test_approve(env):
    worker, handle = await start(env)
    async with worker:
        await wait_for_approval(handle)
        outcome = await handle.execute_update(TriageWorkflow.approve_close, Approval("A-1", "U-04", "approve", "rent proven"))
        assert outcome["outcome"] == "closed" and outcome["details"]["decided_at"]
        result = await handle.result()
    assert result["state"] == "closed" and result["decision"]["approver_id"] == "U-04"
    assert decided() == [("record_decision", "A-1")]


async def test_reject(env):
    worker, handle = await start(env)
    async with worker:
        await wait_for_approval(handle)
        outcome = await handle.execute_update(TriageWorkflow.approve_close, Approval("A-1", "U-06", "reject", "no tenancy contract"))
        assert outcome["outcome"] == "rejected"
        assert (await handle.result())["state"] == "rejected"


async def test_timeout_escalates(env):
    worker, handle = await start(env)
    async with worker:
        result = await handle.result()   # the test server skips the 24 hours
    assert result["state"] == "escalated_timeout"
    assert decided() == [("expire_close_request", 7)]


async def test_validator_refusals(env):
    worker, handle = await start(env)
    async with worker:
        await wait_for_approval(handle)
        assert await refused(handle, "U-03") == "Forbidden"              # no can_approve_close (and asked for the close)
        assert await refused(handle, "U-01") == "Forbidden"              # no can_approve_close
        assert await refused(handle, "U-04", decision="maybe") == "Invalid"
        assert decided() == []                                               # nothing recorded
        recorded.clear()   # the first decision is accepted but not yet recorded, so the workflow is still open
        first = await handle.start_update(TriageWorkflow.approve_close, Approval("A-1", "U-04", "approve"),
                                          wait_for_stage=WorkflowUpdateStage.ACCEPTED)
        assert await refused(handle, "U-05", decision="reject") == "Conflict"   # a second, different decision
        recorded.set()
        assert (await first.result())["outcome"] == "closed"
        await handle.result()
    assert decided() == [("record_decision", "A-1")]


async def test_same_approval_id_twice(env):
    worker, handle = await start(env)
    async with worker:
        await wait_for_approval(handle)
        first = await handle.execute_update(TriageWorkflow.approve_close, Approval("A-1", "U-04", "approve"), id="A-1")
        again = await handle.execute_update(TriageWorkflow.approve_close, Approval("A-1", "U-04", "approve"), id="A-1")
        assert again == first
        await handle.result()
    assert decided() == [("record_decision", "A-1")]


async def test_same_approval_id_while_still_recording(env):
    """Without Temporal's update ID: the workflow itself spots the repeated approval_id."""
    worker, handle = await start(env)
    async with worker:
        await wait_for_approval(handle)
        recorded.clear()
        first = await handle.start_update(TriageWorkflow.approve_close, Approval("A-1", "U-04", "approve"),
                                          wait_for_stage=WorkflowUpdateStage.ACCEPTED)
        again = await handle.start_update(TriageWorkflow.approve_close, Approval("A-1", "U-04", "approve"),
                                          wait_for_stage=WorkflowUpdateStage.ACCEPTED)
        recorded.set()
        assert await again.result() == await first.result()
        await handle.result()
    assert decided() == [("record_decision", "A-1")]


async def test_four_eyes(env):
    """A requester who can approve (U-04) still cannot approve their own close."""
    worker, handle = await start(env, investigator_id="U-04")
    async with worker:
        await wait_for_approval(handle)
        with pytest.raises(WorkflowUpdateFailedError) as e:
            await handle.execute_update(TriageWorkflow.approve_close, Approval("A-1", "U-04", "approve"))
        assert e.value.cause.type == "Forbidden" and "four eyes" in e.value.cause.message
        await handle.execute_update(TriageWorkflow.approve_close, Approval("A-2", "U-06", "approve"))
        assert (await handle.result())["state"] == "closed"


async def wait_for(handle, check):
    while not check(await handle.query(TriageWorkflow.status)):
        await asyncio.sleep(0.1)


async def test_pause_blocks_approval_until_resume(env):
    worker, handle = await start(env)
    async with worker:
        await wait_for_approval(handle)
        await handle.signal(TriageWorkflow.pause, "kill switch off by U-06: test")
        await wait_for(handle, lambda s: s["paused"])
        assert await refused(handle, "U-04") == "Conflict"   # no decision while paused
        await handle.signal(TriageWorkflow.resume)
        await wait_for(handle, lambda s: not s["paused"])
        outcome = await handle.execute_update(TriageWorkflow.approve_close, Approval("A-1", "U-04", "approve"))
        assert outcome["outcome"] == "closed"
        await handle.result()


async def test_switched_off_draft_pauses_then_retries_on_resume(env):
    worker, handle = await start(env, refusals=1)
    async with worker:
        await wait_for(handle, lambda s: s["paused"])
        status = await handle.query(TriageWorkflow.status)
        assert status["state"] == "drafting" and status["draft_id"] is None and "kill switch" in status["pause_reason"]
        assert calls == [("write_draft", "AL-00252")]   # refused once, no tools
        await handle.signal(TriageWorkflow.resume)
        await wait_for_approval(handle)
    assert calls == [("write_draft", "AL-00252"), ("write_draft", "AL-00252"), ("act", 1)]


async def test_timeout_while_paused_waits_for_resume(env):
    worker, handle = await start(env)
    async with worker:
        await wait_for_approval(handle)
        await handle.signal(TriageWorkflow.pause, "kill switch off by U-06: test")
        await env.sleep(25 * 3600)   # past the 24-hour timeout
        status = await handle.query(TriageWorkflow.status)
        assert status["state"] == "expiring" and decided() == []   # no escalation while paused
        await handle.signal(TriageWorkflow.resume)
        assert (await handle.result())["state"] == "escalated_timeout"
    assert decided() == [("expire_close_request", 7)]
