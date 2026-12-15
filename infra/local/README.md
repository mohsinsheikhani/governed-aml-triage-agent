# Local stack

Everything runs in Docker from the root `docker-compose.yml`: the services, the API and the agent's worker.
The compose project is named `aml-triage`, so its containers and its `pgdata` volume do not clash with other projects.

## Quick start

Needs Docker, and an AWS profile `default` in `~/.aws` with Bedrock access in `eu-central-1`
(only the LiteLLM container reads it). From the repo root:

```bash
cp .env.example .env
sed -i "s/^LITELLM_API_KEY=.*/LITELLM_API_KEY=sk-$(openssl rand -hex 24)/" .env          # the agent's virtual key
echo "LITELLM_MASTER_KEY=sk-$(openssl rand -hex 24)" > infra/local/litellm/.env            # LiteLLM's admin key
docker compose up -d --build --wait
```

The first start builds three images, loads the data and embeds the policy chunks (a few minutes).
`--wait` returns when the API is healthy. Then triage Kavita's alert as investigator U-03
(one LLM call, about a minute) and read the saved draft:

```bash
curl -X POST http://127.0.0.1:8000/alerts/AL-00215/triage -H "X-Investigator-Id: U-03"
curl http://127.0.0.1:8000/alerts/AL-00215/workflow -H "X-Investigator-Id: U-03"
curl http://127.0.0.1:8000/alerts/AL-00215/triage -H "X-Investigator-Id: U-03"
```

Later starts are just `docker compose up -d`. Nothing needs to be copied into `.env` after the first start.

## Secrets

| File | Holds | Read by |
|---|---|---|
| `.env` | `LITELLM_API_KEY`, the agent's virtual key; optional Langfuse keys | init, api, worker, killswitch |
| `infra/local/litellm/.env` | `LITELLM_MASTER_KEY`, LiteLLM's admin key | litellm, init, killswitch |

Both are ignored by git. The worker and the API never get the master key.
The init service registers `LITELLM_API_KEY` in LiteLLM as given. If you change it, the next `up` replaces the old key.

## Services

| Service | Port | What it does | Config here |
|---|---|---|---|
| `db` | 5432 | Postgres with pgvector: databases `aml` (bank data, agent tables), `litellm`, `openfga`, `temporal`, `temporal_visibility` | |
| `db-setup` | | One-shot: creates the four other databases if missing, and Temporal's schemas | `init/databases.sh` |
| `litellm` | 4000 | Model gateway. Every model call goes through it; only this container reads `~/.aws` | `litellm/config.yaml`, `litellm/presidio-recognizers.json`, `litellm/.env` |
| `presidio-analyzer`, `presidio-anonymizer` | | Mask names and IDs in the prompt, for LiteLLM's guardrail | |
| `openfga-migrate` | | One-shot: creates or updates OpenFGA's tables | |
| `openfga` | 8080, playground 3000 | Who may see each alert's case folder. Stores live in Postgres and survive restarts | `openfga/model.fga`, `openfga/model.json`, `openfga/seed.py`, `openfga/check.py` |
| `temporal` | 7233 | Runs the triage workflow and keeps its state in Postgres | `temporal/dynamicconfig.yaml` |
| `temporal-ui` | 8233 | Temporal's web UI | |
| `init` | | One-shot: agent key, data, OpenFGA store, Temporal namespace (see below) | `init/` |
| `api` | 8000 | The HTTP API, docs at http://127.0.0.1:8000/docs | `../../api/` |
| `worker` | | The agent's Temporal worker | `../../agent/` |
| `killswitch` | | Not started by `up`. The kill switch command, with the master key | `../../agent/` |

Start order: `db`, then `db-setup`, then `litellm`, `openfga-migrate` and `temporal`, then `openfga`, then `init`,
then `api` and `worker`. The API and the worker start only if `init` succeeded.

LiteLLM maps `triage-draft` to Claude Sonnet 4.6 (`eu.anthropic.claude-sonnet-4-6`) and `policy-embed` to
`cohere.embed-multilingual-v3`, both on Bedrock in `eu-central-1`, using the AWS profile `default`.
The container runs as user 1000 so it can read `~/.aws`; change `user:` in `docker-compose.yml` if your user ID is different.

Inside compose the API, the worker and init use container addresses (`db:5432`, `litellm:4000`, `temporal:7233`,
`openfga:8080`), set in `docker-compose.yml`. They override the `127.0.0.1` addresses in `.env`.

## What init does

`init` runs on every `up`. Each step checks first and skips what is done:

1. Registers `LITELLM_API_KEY` in LiteLLM (`/key/generate` with that exact key): alias `triage-agent`, models
   `triage-draft` and `policy-embed`, budget USD 10 per 30 days, 20 requests and 100,000 tokens a minute, 2 at a time.
2. Loads the bank data with `data/load.py` if `bank.alerts` is missing or empty, creates the agent's tables if
   missing, and embeds the policy chunks that have no embedding yet (49 on the first start).
3. Seeds the OpenFGA store `sadafa-bank` with `openfga/seed.py` if it does not exist.
4. Registers the Temporal namespace `default` if it does not exist.

```bash
docker compose logs init
```

The API finds the OpenFGA store by its name and uses its latest model, so `OPENFGA_STORE_ID` and
`OPENFGA_MODEL_ID` stay empty in `.env`. Set both only to pin another store or model.

## Kill switch

The `killswitch` service runs `python -m src.killswitch` from the worker's image, with the master key:

```bash
docker compose run --rm killswitch status
docker compose run --rm killswitch off --by U-06 --reason "suspected prompt injection"
docker compose run --rm killswitch on --by U-06 --reason "fixed and checked"
```

`status` needs no master key, so `docker compose exec worker python -m src.killswitch status` works too.

## Temporal CLI

The `db-setup` image has the `temporal` CLI. A shell helper:

```bash
tctl() { docker compose run --rm --no-deps --entrypoint temporal db-setup "$@" --address temporal:7233; }
tctl workflow list
tctl workflow show -w triage-AL-00215
```

## OpenFGA check

Nine checks of the model and tuples, for example U-03 may view `AL-00215` and U-01 may not. All should pass:

```bash
docker compose run --rm --no-deps --entrypoint python init /repo/infra/local/openfga/check.py
```

The playground at http://127.0.0.1:3000 cannot reach the local API, so use this command instead.

To load the model and tuples again (after changing `model.fga` or the data):

```bash
docker compose run --rm --no-deps --entrypoint python init /repo/infra/local/openfga/seed.py --reset
```

The API notices the new store on its next check.

## Reset after testing

```bash
# AL-00252 back to open after an approved close
docker compose exec db psql -U aml -d aml -c "UPDATE bank.alerts SET status='open' WHERE alert_id='AL-00252'"

# Make sure the kill switch is on
docker compose run --rm killswitch status

# A workflow stuck waiting that you no longer want
tctl workflow terminate -w triage-AL-00252 --reason "lab cleanup"

# Stop everything and keep the data. The next up skips the load, the key and the seed.
docker compose down

# Stop everything and delete the data. The next up loads it all again (and embeds the 49 policy chunks).
docker compose down -v
```

## Run the API or the worker on the host

For development, stop the container and run the code with uv. `.env` holds the `127.0.0.1` addresses for this.

```bash
docker compose stop worker
cd agent && uv run --env-file ../.env python -m src.worker

docker compose stop api
cd api && uv run --env-file ../.env uvicorn src.main:app --reload
```

The other host commands work the same way, from the repo root:

```bash
uv run --env-file .env infra/local/openfga/check.py
cd agent && uv run --env-file ../.env --env-file ../infra/local/litellm/.env python -m src.killswitch status
```

After changing the API or agent code, rebuild the container: `docker compose up -d --build api worker`.
