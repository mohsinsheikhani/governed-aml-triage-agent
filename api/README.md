# API

The HTTP API for the triage agent. It checks who is asking and whether they may see the alert, then starts
the triage workflow in Temporal and waits for the draft. The agent runs in a separate worker: the API imports
no agent code and reaches it only through Temporal, by name (`TriageWorkflow`, query `status`, update `approve_close`).

The API creates no tables and writes nothing to the database. It reads alerts, saved drafts, tool calls and the kill switch.

## Run

`docker compose up -d` from the repo root runs it as the `api` service on http://127.0.0.1:8000/docs
(see [infra/local](../infra/local/README.md)). To run it on the host instead:

```bash
docker compose stop api
cd api
uv run --env-file ../.env uvicorn src.main:app      # http://127.0.0.1:8000/docs
uv run pytest
```

Settings come from environment variables (`src/config/settings.py`), see `../.env.example`.
A `.env` file is read too, but real environment variables win.

## Endpoints

Every request names the investigator in an `X-Investigator-Id` header, for example `U-03`. There is no login yet,
so the header is trusted as sent, on AWS too. That is why the AWS load balancer accepts only your own IP.

| Endpoint | What it does |
|---|---|
| `POST /alerts/{id}/triage` | Start a triage and return the draft and the tools' actions. A close comes back as `waiting_for_approval` |
| `POST /alerts/{id}/approval` | Approve or reject a close. Body: `approval_id`, `decision` (`approve` or `reject`), `comment`. The header is the approver |
| `GET /alerts/{id}/workflow` | The workflow's state, decision and outcome |
| `GET /alerts/{id}/triage` | The latest saved draft and its tool calls. No LLM call |

## Access control

Before any request, OpenFGA must say the caller `can_view` the alert's `case_folder`.
If OpenFGA cannot answer, the API refuses (503): it fails closed.

The API uses the newest OpenFGA store named `sadafa-bank` (`OPENFGA_STORE_NAME`) and its latest model, looked up
at startup and kept. If `OPENFGA_STORE_ID` and `OPENFGA_MODEL_ID` are both set, those win.

`POST /alerts/{id}/triage`

| Code | When |
|---|---|
| 201 | Draft saved and tools run. `state` is `done` or `waiting_for_approval` |
| 401 | No `X-Investigator-Id` |
| 404 | No such alert |
| 403 | OpenFGA says no |
| 409 | A triage for this alert is still waiting for approval |
| 502 | The model gave no usable draft |
| 503 | OpenFGA or Temporal down, kill switch off, or the run was paused |

## Human approval

A close waits in the workflow until a person decides it. The workflow checks the approver has `can_approve_close`,
is not the investigator who asked for the close (four eyes), and the decision is `approve` or `reject`.
The same `approval_id` sent again returns the first result and changes nothing.

`POST /alerts/{id}/approval`

| Code | When |
|---|---|
| 200 | Decided, or the same `approval_id` again |
| 401 | No header |
| 404 | No such alert, or no triage workflow for it |
| 403 | OpenFGA says no; or no `can_approve_close`; or four eyes |
| 409 | Paused, already decided, workflow finished, or no close waiting |
| 422 | Decision not `approve` or `reject` |
| 503 | OpenFGA or Temporal down |

## Kill switch

The API reads the switch from `agent.kill_switch_events`. While the last event is `off`, `POST .../triage` answers 503
and starts nothing. The API cannot switch it: that is an administrator's command, run with the agent.

## Docker

Build from the repo root, so the workspace lock file is included:

```bash
docker build -f api/Dockerfile -t aml-triage-api .
```

`docker compose up` builds it and runs it with the container addresses of the other services.
