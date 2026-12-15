"""The triage agent as a LangGraph graph. Run once, outside Temporal:

    uv run --env-file ../.env python -m src.graph.triage AL-00215 [INVESTIGATOR_ID]

load alert -> gather evidence -> find policies -> draft (LLM) -> check citations -> save draft -> act (tools)

The investigator ID is recorded with the draft. The access check is done by the API before a run, not here.
"""
import json
import sys
from typing import TypedDict

import anthropic
import httpx
from langfuse.langchain import CallbackHandler
from langgraph.graph import END, START, StateGraph

from src.graph.draft import write_draft
from src.services import store
from src.services.db import connect
from src.services.evidence import find_policies, gather, load_alert
from src.services.tracing import langfuse
from src.tools import actions


class State(TypedDict, total=False):
    alert_id: str
    investigator_id: str | None   # who asked for the run
    alert: dict
    evidence: list[dict]
    policies: list[dict]
    draft: dict
    usage: dict
    unknown_citations: list[str]
    saved: dict                    # the draft as saved in agent.drafts, with its draft_id
    actions: list[dict]            # what the tools did
    actions_skipped: str | None    # why no tool ran, if none did


def load_alert_node(state):
    with connect() as conn:
        return {"alert": load_alert(conn, state["alert_id"])}


def gather_evidence_node(state):
    with connect() as conn:
        return {"evidence": gather(conn, state["alert"])}


def find_policies_node(state):
    with connect() as conn:
        return {"policies": find_policies(conn, state["alert"], state["evidence"])}


def draft_node(state):
    draft, usage = write_draft(state["alert"], state["evidence"], state["policies"])
    return {"draft": draft, "usage": usage}


def check_citations_node(state):
    """Reports IDs the LLM was never given. It does not judge whether a real ID supports the statement."""
    known = {state["alert_id"]} | {i["id"] for i in state["evidence"] + state["policies"]}
    draft = state["draft"]
    findings = draft["evidence_for_concern"] + draft["evidence_for_ordinary_explanation"] + draft["policy_basis"]
    cited = {i for f in findings for i in f["evidence_ids"]}
    return {"unknown_citations": sorted(cited - known)}


def save_draft_node(state):
    """Saved before acting, so every tool call points at its draft_id."""
    result = {k: state[k] for k in ("alert_id", "investigator_id", "draft", "unknown_citations", "usage")}
    with connect() as conn:
        return {"saved": store.save(conn, result)}


def act_node(state):
    """Always a case note, then escalate or ask to close, as the draft recommends. The LLM does not pick the tool."""
    if not state.get("investigator_id"):
        return {"actions": [], "actions_skipped": "No investigator ID, so no one to act for."}
    if state["unknown_citations"]:
        return {"actions": [], "actions_skipped": f"The draft cites IDs it was never given: {', '.join(state['unknown_citations'])}."}
    args = (state["alert_id"], state["investigator_id"], state["draft"]["rationale"], state["saved"]["draft_id"])
    follow_up = actions.escalate_alert if state["draft"]["recommendation"] == "escalate" else actions.close_alert
    return {"actions": [actions.add_case_note(*args), follow_up(*args)], "actions_skipped": None}


STEPS = {
    "load_alert": load_alert_node,
    "gather_evidence": gather_evidence_node,
    "find_policies": find_policies_node,
    "write_draft": draft_node,
    "check_citations": check_citations_node,
    "save_draft": save_draft_node,
    "act": act_node,
}
# Iteration budget: each step runs once. LangGraph counts the start as a step, hence + 1.
# If a loop is ever added, a run that goes round it stops with GraphRecursionError instead of calling the model again.
STEP_LIMIT = len(STEPS) + 1


def build(act=True):
    """act=False stops after save_draft: the workflow runs act separately, so a kill switch can pause in between."""
    graph = StateGraph(State)
    previous = START
    for name, step in STEPS.items():
        if name == "act" and not act:
            break
        graph.add_node(name, step)
        graph.add_edge(previous, name)
        previous = name
    graph.add_edge(previous, END)
    return graph.compile()


class SwitchedOff(Exception):
    """The gateway refused the agent's key: the kill switch is off (the key is blocked in LiteLLM)."""


def _refused_key(error):
    """True when LiteLLM answered 401 "Key is blocked", from either model call (embeddings or draft)."""
    if isinstance(error, anthropic.AuthenticationError):
        return "blocked" in str(error)
    if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 401:
        return "blocked" in error.response.text
    return False


def triage(alert_id, investigator_id=None, act=True):
    """Each run is one Langfuse trace: a span per step, and the LLM call as a generation.

    act=False: draft and save only, with no tools (the workflow then calls act_on).
    """
    with langfuse.start_as_current_observation(name="triage", input={"alert_id": alert_id, "investigator_id": investigator_id}) as trace:
        try:
            state = build(act).invoke({"alert_id": alert_id, "investigator_id": investigator_id},
                                      config={"callbacks": [CallbackHandler()], "recursion_limit": STEP_LIMIT})
        except (anthropic.AuthenticationError, httpx.HTTPStatusError) as e:
            if _refused_key(e):
                trace.update(output={"switched_off": True})
                raise SwitchedOff("The AI is switched off for this agent. No draft was made.") from None
            raise
        trace.update(output={"recommendation": state["draft"]["recommendation"]})
    return {**state["saved"], "actions": state.get("actions", []), "actions_skipped": state.get("actions_skipped")}


def act_on(saved):
    """The act step on its own, for a draft already saved (the workflow's second activity)."""
    state = {"alert_id": saved["alert_id"], "investigator_id": saved["investigator_id"], "draft": saved["draft"],
             "unknown_citations": saved["unknown_citations"], "saved": saved}
    return act_node(state)


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit("usage: python -m src.graph.triage ALERT_ID [INVESTIGATOR_ID]")
    try:
        print(json.dumps(triage(*sys.argv[1:]), indent=2, ensure_ascii=False))
    except SwitchedOff as e:
        sys.exit(f"{e} {sys.argv[1]} stays with the investigator.")   # exit code 1, no traceback
    finally:
        langfuse.flush()
