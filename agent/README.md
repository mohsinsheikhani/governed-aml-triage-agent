# Agent

The triage agent and its Temporal worker. For one alert it gathers the bank's records, finds the policy sections
that apply, asks the model for a draft (one LLM call), checks the draft's citations, saves it, then acts on it:
a case note, and either an escalation to the MLRO queue or a request to close. A close waits in the workflow
until a second person approves or rejects it.

The API starts the work through Temporal by name: workflow `TriageWorkflow` on task queue `triage`, ID `triage-<alert_id>`,
query `status`, update `approve_close`. The agent imports no API code, and the API imports none of this.

Every model call goes through the LiteLLM gateway with the agent's virtual key: `triage-draft` for the draft,
`policy-embed` for the policy search. The agent never calls Bedrock itself.

Locally the worker runs the graph in-process. On AWS the draft step (the graph up to the saved draft) runs in
Amazon Bedrock AgentCore Runtime: when `AGENT_RUNTIME_ARN` is set, the `write_draft` activity calls the runtime
with `InvokeAgentRuntime` instead. The worker keeps everything else (the workflow, the tools, the approval wait),
because it must poll the Temporal queue all the time and AgentCore runs only per call.

## Layout

| Path | What it holds |
|---|---|
| `src/worker.py` | The Temporal worker: runs the workflow and its activities |
| `src/killswitch.py` | The kill switch command (administrator only) |
| `src/runtime.py` | The draft graph as an AgentCore Runtime agent (AWS only): `/invocations` and `/ping` on port 8080 |
| `src/workflows/triage.py` | `TriageWorkflow`: draft, act, wait for approval. No I/O |
| `src/workflows/activities.py` | The workflow's activities: all its I/O |
| `src/graph/triage.py` | The LangGraph graph: load alert, gather evidence, find policies, draft, check citations, save, act |
| `src/graph/draft.py` | The only step that calls the LLM, with the prompt and the draft's schema |
| `src/tools/actions.py` | Case note, escalate, close request, approval and expiry. Every call is logged in `agent.tool_calls` |
| `src/services/` | Postgres, evidence queries, policy search (embeddings), saved drafts, Langfuse client, the AgentCore Runtime call (`agent_runtime.py`) |
| `src/privacy/` | Masking for Langfuse traces, and the placeholders that keep names and accounts out of the prompt |
| `src/config/settings.py` | Settings, read from environment variables |
| `tests/` | The workflow with mocked activities, and the names the API depends on |

## Run

`docker compose up -d` from the repo root runs the worker as the `worker` service, with the data loaded
(see [infra/local](../infra/local/README.md)). To run it on the host instead, stop that container first:

```bash
docker compose stop worker
cd agent
uv run --env-file ../.env python -m src.worker                       # the worker, waits for triage requests
uv run --env-file ../.env python -m src.graph.triage AL-00215 U-03    # or one run without Temporal (one LLM call)
```

Settings come from environment variables (`src/config/settings.py`), see `../.env.example`.
A `.env` file is read too, but real environment variables win. With the `LANGFUSE_*` keys set, each run is one
Langfuse trace, masked before it leaves the process. Without them the agent runs untraced.

## Kill switch

One command stops the agent. `off` records who and why in `agent.kill_switch_events` (the API then starts no new triage),
blocks the agent's virtual key in LiteLLM, and pauses every running triage workflow. `on` does the reverse.
It needs the LiteLLM master key, which lives in LiteLLM's own env file, not in `.env`.
In docker compose, the `killswitch` service has both files:

```bash
docker compose run --rm killswitch status
docker compose run --rm killswitch off --by U-06 --reason "suspected prompt injection"
docker compose run --rm killswitch on --by U-06 --reason "fixed and checked"
```

On the host:

```bash
cd agent
uv run --env-file ../.env --env-file ../infra/local/litellm/.env python -m src.killswitch off --by U-06 --reason "suspected prompt injection"
uv run --env-file ../.env --env-file ../infra/local/litellm/.env python -m src.killswitch on --by U-06 --reason "fixed and checked"
uv run --env-file ../.env python -m src.killswitch status
```

A paused workflow finishes the step in progress and starts nothing new. If the gateway refuses the model call,
the workflow pauses itself and tries the draft again once the switch is back on.

## Tests

```bash
cd agent
uv run pytest
```

No services and no LLM: Temporal's time-skipping test server runs the workflow with mocked activities, so the 24-hour approval timeout takes seconds.

## Docker

Build from the repo root, so the workspace lock file is included. Both images run as a non-root user.

```bash
docker build -f agent/Dockerfile -t aml-triage-agent .                                                   # the worker
docker build -f agent/Dockerfile --target runtime --platform linux/arm64 -t aml-triage-agent-runtime .   # AgentCore Runtime
```

`docker compose up` builds the worker and runs it as the `worker` service, with the container addresses of the other services.

The runtime image is for AWS only. AgentCore Runtime runs ARM64 containers. The Dockerfile installs the ARM64 wheels
with uv on the build machine and only copies files into the ARM64 stage, so it builds on an x86 machine without emulation.
On AWS the runtime reads the virtual key and the database password from Secrets Manager itself
(`LITELLM_API_KEY_SECRET`, `DB_PASSWORD_SECRET`), because AgentCore passes plain environment variables only.
