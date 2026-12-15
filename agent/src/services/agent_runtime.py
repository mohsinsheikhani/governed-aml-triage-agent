"""Calls the draft graph in Amazon Bedrock AgentCore Runtime (src/runtime.py), for the worker on AWS.

Used when Settings.AGENT_RUNTIME_ARN is set. Locally it is empty and the worker runs the graph in-process.
"""
import json
import time
import uuid

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from src.config import Settings
from src.graph.triage import SwitchedOff

# Refused before the agent ran, so trying again cannot make a second LLM call.
NOT_STARTED = {"ThrottlingException", "RetryableConflictException"}


def client():
    """A new client, so every draft opens a fresh connection. The worker reaches AgentCore through the NAT gateway,
    which drops connections idle for 350 s; reusing one after that fails with ConnectionClosedError.
    A draft takes a minute or two; AgentCore allows 15 minutes for a synchronous call, so wait a little longer.
    No automatic retries: one alert gets one draft call. _call retries only errors that are safe to try again.
    """
    return boto3.client("bedrock-agentcore", region_name=Settings.AWS_REGION,
                        config=Config(read_timeout=960, connect_timeout=10, retries={"total_max_attempts": 1}))


def session_id(alert_id):
    """The same session ID for every draft of one alert. AgentCore needs at least 33 characters."""
    return f"triage-{alert_id}-{uuid.uuid5(uuid.NAMESPACE_URL, f'aml-triage/{alert_id}')}"


def _call(payload, alert_id, attempts=3):
    agentcore = client()
    for attempt in range(1, attempts + 1):
        try:
            return agentcore.invoke_agent_runtime(agentRuntimeArn=Settings.AGENT_RUNTIME_ARN,
                                                  runtimeSessionId=session_id(alert_id),
                                                  contentType="application/json", accept="application/json",
                                                  payload=json.dumps(payload).encode())
        except ClientError as e:
            if e.response["Error"]["Code"] not in NOT_STARTED or attempt == attempts:
                raise
            time.sleep(2 ** attempt)


def write_draft(alert_id, investigator_id):
    """The saved draft, as triage(alert_id, investigator_id, act=False) returns it in-process."""
    started = time.monotonic()
    print(f"invoke AgentCore runtime for {alert_id} (session {session_id(alert_id)})", flush=True)
    response = _call({"alert_id": alert_id, "investigator_id": investigator_id}, alert_id)
    result = json.loads(response["response"].read())
    print(f"AgentCore runtime answered for {alert_id} in {time.monotonic() - started:.0f} s", flush=True)
    if "switched_off" in result:
        raise SwitchedOff(result["switched_off"])
    return result["saved"]
