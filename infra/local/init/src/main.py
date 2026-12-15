"""One-shot setup for the local stack. The init service runs it on every `docker compose up`.

Each step checks first and skips what is already done, so it is safe to rerun:
1. Register the agent's virtual key (LITELLM_API_KEY from .env) in LiteLLM, with its models, budget and limits.
2. Load the bank data (data/load.py) if bank.alerts is missing or empty. Create the agent's tables if missing.
   Embed the policy chunks that have no embedding yet, through LiteLLM with the agent's key.
3. Seed the OpenFGA store (infra/local/openfga/seed.py) if no store named sadafa-bank exists.
4. Register the Temporal namespace if missing.
The databases and Temporal's schema are made before this, by the db-setup service (infra/local/init/databases.sh).
Exits non-zero on any failure, so the API and the worker do not start.
"""
import asyncio
import sys
import time

import httpx
import psycopg
from google.protobuf.duration_pb2 import Duration
from temporalio.api.workflowservice.v1 import DescribeNamespaceRequest, RegisterNamespaceRequest
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

from src.config import Settings

sys.path[:0] = [f"{Settings.REPO_DIR}/data", f"{Settings.REPO_DIR}/infra/local/openfga"]
import load   # noqa: E402  data/load.py
import seed   # noqa: E402  infra/local/openfga/seed.py
from openfga_sdk import ClientConfiguration   # noqa: E402
from openfga_sdk.sync import OpenFgaClient    # noqa: E402

# The agent's key: only the two models, a budget and rate limits. Same values as in infra/local/README.md.
AGENT_KEY = {"key_alias": "triage-agent", "models": ["triage-draft", "policy-embed"],
             "max_budget": 10, "budget_duration": "30d", "rpm_limit": 20, "tpm_limit": 100000,
             "max_parallel_requests": 2}


def step(name):
    print(f"\n== {name}", flush=True)


def wait_for(name, probe):
    """Call probe() until it returns without raising, or give up after WAIT_SECONDS."""
    deadline = time.monotonic() + Settings.WAIT_SECONDS
    while True:
        try:
            return probe()
        except Exception as e:
            if time.monotonic() > deadline:
                raise RuntimeError(f"{name} did not answer in {Settings.WAIT_SECONDS} s ({type(e).__name__}: {e})") from e
            time.sleep(2)


def register_agent_key():
    step("LiteLLM: the agent's virtual key")
    key, master = Settings.LITELLM_API_KEY, Settings.LITELLM_MASTER_KEY
    if not key or not key.startswith("sk-") or len(key) < 16:
        sys.exit("LITELLM_API_KEY in .env must start with sk- and be at least 16 characters: sk-$(openssl rand -hex 24)")
    if not master:
        sys.exit("LITELLM_MASTER_KEY is not set. Create infra/local/litellm/.env, see infra/local/README.md.")
    admin = httpx.Client(base_url=Settings.LITELLM_URL, headers={"Authorization": f"Bearer {master}"}, timeout=30)
    wait_for("LiteLLM", lambda: admin.get("/health/liveliness").raise_for_status())

    r = admin.get("/key/info", params={"key": key})
    if r.status_code == 200:
        print(f"key {AGENT_KEY['key_alias']} already registered: skipped")
        return
    if r.status_code in (401, 403):
        sys.exit(f"LiteLLM refused the master key ({r.status_code}). Check infra/local/litellm/.env.")
    # LITELLM_API_KEY changed since the last run: drop the old key with the same alias, then register the new one.
    old = admin.post("/key/delete", json={"key_aliases": [AGENT_KEY["key_alias"]]})
    if old.status_code == 200:
        print(f"removed the old key with alias {AGENT_KEY['key_alias']}")
    r = admin.post("/key/generate", json={"key": key, **AGENT_KEY})
    if r.status_code != 200:
        sys.exit(f"LiteLLM /key/generate failed ({r.status_code}): {r.text[:300]}")
    print(f"key {AGENT_KEY['key_alias']} registered: models {AGENT_KEY['models']}, budget USD {AGENT_KEY['max_budget']} "
          f"per {AGENT_KEY['budget_duration']}, {AGENT_KEY['rpm_limit']} rpm, {AGENT_KEY['tpm_limit']} tpm, "
          f"{AGENT_KEY['max_parallel_requests']} parallel")


def load_data():
    step("Postgres: bank data, agent tables, policy embeddings")
    with psycopg.connect(Settings.DATABASE_URL) as conn:
        loaded = conn.execute("SELECT to_regclass('bank.alerts') IS NOT NULL").fetchone()[0]
        alerts = conn.execute("SELECT count(*) FROM bank.alerts").fetchone()[0] if loaded else 0
    if alerts:
        print(f"bank already loaded ({alerts} alerts): skipped")
        with psycopg.connect(Settings.DATABASE_URL) as conn:
            conn.execute(load.AGENT_SCHEMA)   # CREATE ... IF NOT EXISTS: adds tables that are new since the load
    else:
        with psycopg.connect(Settings.DATABASE_URL) as conn:   # one transaction, committed on success
            load.load(conn)
    with psycopg.connect(Settings.DATABASE_URL) as conn:
        load.embed_policies(conn)   # only chunks with no embedding; prints how many


def seed_openfga():
    step("OpenFGA: access model and tuples")
    config = ClientConfiguration(api_url=Settings.OPENFGA_API_URL)

    def find():
        with OpenFgaClient(config) as fga:
            return seed.find_store(fga, Settings.OPENFGA_STORE_NAME)
    store_id = wait_for("OpenFGA", find)
    if store_id:
        print(f"store {Settings.OPENFGA_STORE_NAME} exists ({store_id}): skipped")
        return
    store_id, model_id, tuples = seed.seed(Settings.OPENFGA_API_URL, Settings.OPENFGA_STORE_NAME)
    print(f"store {Settings.OPENFGA_STORE_NAME} seeded: store {store_id}, model {model_id}, {len(tuples)} tuples")


async def temporal_namespace():
    step("Temporal: namespace")
    ns = Settings.TEMPORAL_NAMESPACE
    client = await wait_for_async("Temporal", lambda: Client.connect(Settings.TEMPORAL_ADDRESS, namespace=ns))
    try:
        await client.workflow_service.describe_namespace(DescribeNamespaceRequest(namespace=ns))
        print(f"namespace {ns} exists: skipped")
    except RPCError as e:
        if e.status != RPCStatusCode.NOT_FOUND:
            raise
        retention = Duration(seconds=Settings.TEMPORAL_RETENTION_DAYS * 86400)
        await client.workflow_service.register_namespace(
            RegisterNamespaceRequest(namespace=ns, workflow_execution_retention_period=retention))
        print(f"namespace {ns} registered, retention {Settings.TEMPORAL_RETENTION_DAYS} days")
    # A new namespace takes a few seconds to reach every Temporal service. Wait until it serves requests.
    await wait_for_async("the Temporal namespace", lambda: client.count_workflows())


async def wait_for_async(name, probe):
    deadline = time.monotonic() + Settings.WAIT_SECONDS
    while True:
        try:
            return await probe()
        except Exception as e:
            if time.monotonic() > deadline:
                raise RuntimeError(f"{name} did not answer in {Settings.WAIT_SECONDS} s ({type(e).__name__}: {e})") from e
            await asyncio.sleep(2)


def main():
    if not Settings.DATABASE_URL:
        sys.exit("DATABASE_URL is not set.")
    start = time.monotonic()
    register_agent_key()
    load_data()
    seed_openfga()
    asyncio.run(temporal_namespace())
    print(f"\ninit done in {time.monotonic() - start:.1f} s", flush=True)


if __name__ == "__main__":
    main()
