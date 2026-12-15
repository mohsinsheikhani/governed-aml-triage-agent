"""The workflow's activities: all its I/O. Plain functions, run in the worker's thread pool (src/worker.py).

Registered under their function names, which the workflow (src/workflows/triage.py) calls them by.
"""
from temporalio import activity
from temporalio.exceptions import ApplicationError

from src.config import Settings
from src.graph.triage import SwitchedOff, act_on, triage
from src.services import agent_runtime
from src.services.tracing import langfuse
from src.tools import actions
from src.workflows.triage import SWITCHED_OFF


@activity.defn
def load_approvers() -> list[str]:
    return actions.approvers()


@activity.defn
def write_draft(alert_id: str, investigator_id: str) -> dict:
    """Draft (one LLM call) and save it. No tools: act is a separate activity. The workflow does not retry it.

    If the gateway refuses the agent's key (kill switch), this fails with type SwitchedOff and nothing is saved.
    On AWS (AGENT_RUNTIME_ARN set) the graph runs in AgentCore Runtime; locally it runs here, in-process.
    """
    try:
        if Settings.AGENT_RUNTIME_ARN:
            return agent_runtime.write_draft(alert_id, investigator_id)
        return triage(alert_id, investigator_id, act=False)
    except SwitchedOff as e:
        raise ApplicationError(str(e), type=SWITCHED_OFF, non_retryable=True) from None
    finally:
        langfuse.flush()


@activity.defn
def act(saved: dict) -> dict:
    """The tools for a saved draft: case note, then escalate or ask to close (src/tools/actions.py)."""
    return act_on(saved)


@activity.defn
def record_decision(request: dict, decision: dict) -> dict:
    return actions.record_decision(request, decision)


@activity.defn
def expire_close_request(request: dict) -> dict:
    return actions.expire_close_request(request)


ALL = [load_approvers, write_draft, act, record_decision, expire_close_request]
