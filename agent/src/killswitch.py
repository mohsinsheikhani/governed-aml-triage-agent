"""The kill switch: one command stops model traffic at the gateway and pauses running triage workflows.

In docker compose (from the repo root), the killswitch service has both env files:

    docker compose run --rm killswitch off --by U-06 --reason "suspected prompt injection"

On the host, run from agent/. The master key is in LiteLLM's own env file, so pass both files:

    uv run --env-file ../.env --env-file ../infra/local/litellm/.env python -m src.killswitch off --by U-06 --reason "suspected prompt injection"
    uv run --env-file ../.env --env-file ../infra/local/litellm/.env python -m src.killswitch on  --by U-06 --reason "fixed and checked"
    uv run --env-file ../.env python -m src.killswitch status

off, in this order:
1. Records who, why and when in agent.kill_switch_events. From then on the API starts no new triage.
2. Blocks the agent's virtual key in LiteLLM: every model call it makes is refused (401 "Key is blocked").
3. Sends the pause signal to every running triage workflow. Each finishes the step in progress and starts nothing new.
4. Checks both took effect, and records how long each step took.
on does the reverse: unblock the key, resume the workflows, record it.

Needs the LiteLLM master key (LITELLM_MASTER_KEY), so only an administrator can run it.
"""
import argparse
import asyncio
import sys
import time

import httpx
from psycopg.types.json import Jsonb
from temporalio.client import Client

from src.config import Settings
from src.services.db import connect
from src.workflows.triage import TriageWorkflow

RUNNING = 'WorkflowType="TriageWorkflow" AND ExecutionStatus="Running"'
LAST_EVENT = "SELECT action, by_user, reason, at FROM agent.kill_switch_events ORDER BY event_id DESC LIMIT 1"


def current():
    """The last 'off' event if the switch is off now, else None."""
    with connect() as conn:
        row = conn.execute(LAST_EVENT).fetchone()
    if row and row[0] == "off":
        return {"by": row[1], "reason": row[2], "at": row[3].isoformat()}
    return None


def _gateway(off):
    """Block or unblock the agent's key. Raises if LiteLLM refuses."""
    r = httpx.post(f"{Settings.LITELLM_URL}/key/{'block' if off else 'unblock'}", timeout=10,
                   headers={"Authorization": f"Bearer {Settings.LITELLM_MASTER_KEY}"}, json={"key": Settings.LITELLM_API_KEY})
    r.raise_for_status()


def _gateway_refuses():
    """Ask the gateway, with the agent's key, for a tiny embedding. True if it is refused as blocked."""
    r = httpx.post(f"{Settings.LITELLM_URL}/v1/embeddings", timeout=30,
                   headers={"Authorization": f"Bearer {Settings.LITELLM_API_KEY}"},
                   json={"model": Settings.EMBED_MODEL, "input": ["kill switch check"]})
    return r.status_code == 401 and "blocked" in r.text


async def _signal_all(off, reason):
    client = await Client.connect(Settings.TEMPORAL_ADDRESS, namespace=Settings.TEMPORAL_NAMESPACE)
    handles = []
    async for wf in client.list_workflows(RUNNING):
        handle = client.get_workflow_handle(wf.id, run_id=wf.run_id)
        if off:
            await handle.signal(TriageWorkflow.pause, reason)
        else:
            await handle.signal(TriageWorkflow.resume)
        handles.append(handle)
    return handles


async def _wait_until(handles, paused, timeout=30):
    """Query each workflow until it reports paused (or resumed). Returns their states."""
    deadline = time.monotonic() + timeout
    while True:
        states = {h.id: await h.query(TriageWorkflow.status) for h in handles}
        if all(s["paused"] == paused for s in states.values()) or time.monotonic() > deadline:
            return {k: {"state": s["state"], "paused": s["paused"], "draft_id": s["draft_id"]} for k, s in states.items()}
        await asyncio.sleep(0.2)


def switch(action, by, reason):
    off = action == "off"
    start = time.monotonic()
    timings = {}

    def lap(name):
        timings[name] = round(time.monotonic() - start, 3)

    with connect() as conn:
        event_id = conn.execute("INSERT INTO agent.kill_switch_events (action, by_user, reason) VALUES (%s, %s, %s) RETURNING event_id",
                                (action, by, reason)).fetchone()[0]
    lap("recorded")
    _gateway(off)
    lap("key_blocked" if off else "key_unblocked")
    if off:
        if not _gateway_refuses():
            print("WARNING: the gateway still accepts the agent's key", file=sys.stderr)
        lap("gateway_refuses")
    handles = asyncio.run(_signal_all(off, f"kill switch off by {by}: {reason}"))
    lap("workflows_signalled")
    states = asyncio.run(_wait_until(handles, paused=off)) if handles else {}
    lap("workflows_paused" if off else "workflows_resumed")

    with connect() as conn:
        conn.execute("UPDATE agent.kill_switch_events SET timings = %s, workflows = %s WHERE event_id = %s",
                     (Jsonb(timings), Jsonb(states), event_id))
    print(f"kill switch {action.upper()} by {by}: {reason}")
    for name, seconds in timings.items():
        print(f"  {seconds:7.3f} s  {name}")
    for wf, s in states.items():
        print(f"  {wf}: state {s['state']}, paused {s['paused']}, draft {s['draft_id']}")
    if not handles:
        print("  no running workflows")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["off", "on", "status"])
    parser.add_argument("--by", help="who is switching it, e.g. U-06")
    parser.add_argument("--reason", help="why")
    args = parser.parse_args()
    if args.action == "status":
        print(current() or "on: the AI is running")
        return
    if not args.by or not args.reason:
        parser.error("off and on need --by and --reason")
    if not Settings.LITELLM_MASTER_KEY:
        sys.exit("LITELLM_MASTER_KEY is not set. Pass LiteLLM's env file: --env-file ../infra/local/litellm/.env")
    switch(args.action, args.by, args.reason)


if __name__ == "__main__":
    main()
