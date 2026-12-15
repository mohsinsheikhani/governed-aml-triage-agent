"""The draft graph as an Amazon Bedrock AgentCore Runtime agent. Used on AWS only; locally the worker runs the graph itself.

The worker's write_draft activity calls it with InvokeAgentRuntime (src/services/agent_runtime.py).
One invocation is one draft: load alert, gather evidence, find policies, draft (LLM), check citations, save.
The tools (act) stay in the worker, so the kill switch can still pause between the draft and the tools.

The container serves POST /invocations and GET /ping on port 8080 (BedrockAgentCoreApp).
AgentCore passes plain environment variables only, so the two secrets are read here with the runtime's role:
the agent's LiteLLM virtual key once at start, the database password on every call (RDS rotates it).
"""
import json
import os

import boto3

from src.config import Settings

secrets = boto3.client("secretsmanager", region_name=Settings.AWS_REGION)


def _secret(secret_id):
    return secrets.get_secret_value(SecretId=secret_id)["SecretString"]


# Before the graph is imported: its modules read the key from Settings when they call LiteLLM.
if Settings.LITELLM_API_KEY_SECRET:
    Settings.LITELLM_API_KEY = _secret(Settings.LITELLM_API_KEY_SECRET)

from bedrock_agentcore import BedrockAgentCoreApp  # noqa: E402

from src.graph.triage import SwitchedOff, triage  # noqa: E402
from src.services.tracing import langfuse  # noqa: E402

app = BedrockAgentCoreApp()


@app.entrypoint
def draft(payload):
    """{"alert_id", "investigator_id"} -> {"saved": the saved draft} or {"switched_off": why}. Other errors fail the call."""
    if Settings.DB_PASSWORD_SECRET:   # libpq reads PGPASSWORD when it connects
        os.environ["PGPASSWORD"] = json.loads(_secret(Settings.DB_PASSWORD_SECRET))["password"]
    alert_id, investigator_id = payload["alert_id"], payload.get("investigator_id")
    print(f"draft {alert_id} for {investigator_id}", flush=True)
    try:
        saved = triage(alert_id, investigator_id, act=False)
    except SwitchedOff as e:
        print(f"draft {alert_id}: switched off", flush=True)
        return {"switched_off": str(e)}
    finally:
        langfuse.flush()
    print(f"draft {alert_id}: draft_id {saved['draft_id']}, {saved['draft']['recommendation']}, "
          f"{saved['usage']['input_tokens']} in / {saved['usage']['output_tokens']} out tokens, "
          f"unknown citations {len(saved['unknown_citations'])}", flush=True)
    return {"saved": saved}


if __name__ == "__main__":
    app.run()
