# /// script
# requires-python = ">=3.14"
# dependencies = [
#     "openfga-sdk>=0.11.0",
# ]
# ///
"""Load the Sadafa Bank access model and tuples into an OpenFGA store named sadafa-bank.

The init service runs this on `docker compose up` when the store is missing. By hand, from the repo root:
    uv run --env-file .env infra/local/openfga/seed.py            # skips if the store exists
    uv run --env-file .env infra/local/openfga/seed.py --reset    # deletes the store and loads it again

OpenFGA keeps its stores in Postgres, so they survive restarts. The API and check.py find the store by its name
and use its latest model, so no IDs go in .env. Reads the synthetic data in data/bank/.
The model is written from model.json. After changing model.fga, regenerate it with:
    docker run --rm -v "$PWD/infra/local/openfga":/w openfga/cli model transform --file /w/model.fga > infra/local/openfga/model.json
"""
import argparse
import json
import os
from collections import Counter
from pathlib import Path

from openfga_sdk import ClientConfiguration, CreateStoreRequest
from openfga_sdk.client.models import ClientTuple
from openfga_sdk.sync import OpenFgaClient

HERE = Path(__file__).parent
DATA = HERE.parents[2] / "data" / "bank"
API_URL = os.getenv("OPENFGA_API_URL", "http://127.0.0.1:8080")
STORE_NAME = os.getenv("OPENFGA_STORE_NAME", "sadafa-bank")
MAX_PER_WRITE = 100  # OpenFGA's default limit on tuples in one Write call

# L1 teams. Approvers come from users.jsonl (can_approve_close). U-08, the branch manager, gets no access.
TEAMS = {"U-01": "dubai", "U-02": "abu_dhabi", "U-03": "northern"}
DOCUMENT_KINDS = ["kyc", "transactions", "notes"]


def rows(name):
    return [json.loads(line) for line in (DATA / f"{name}.jsonl").read_text().splitlines() if line.strip()]


def region_id(emirate):
    return emirate.lower().replace(" ", "_")  # "Ras Al Khaimah" -> "ras_al_khaimah"


def build_tuples():
    branch_region = {b["branch_id"]: region_id(b["emirate"]) for b in rows("branches")}
    customer_branch = {c["customer_id"]: c["branch_id"] for c in rows("customers")}
    tuples = []

    for user_id, team in TEAMS.items():
        tuples.append((f"user:{user_id}", "member", f"team:{team}"))
    for user in rows("users"):
        if user["can_approve_close"] and user["active"]:
            tuples.append((f"user:{user['user_id']}", "approver", "bank:sadafa"))
    team_regions = sorted({(TEAMS[ub["user_id"]], branch_region[ub["branch_id"]])
                           for ub in rows("user_branches") if ub["user_id"] in TEAMS})
    for team, region in team_regions:
        tuples.append((f"team:{team}", "assigned_team", f"region:{region}"))

    for alert in rows("alerts"):
        folder = f"case_folder:{alert['alert_id']}"
        tuples.append(("bank:sadafa", "bank", folder))
        tuples.append((f"region:{branch_region[customer_branch[alert['customer_id']]]}", "region", folder))
        tuples.append((f"user:{alert['assigned_to']}", "assignee", folder))
        for kind in DOCUMENT_KINDS:
            tuples.append((folder, "parent", f"document:{alert['alert_id']}-{kind}"))
    return tuples


def find_store(fga, name=STORE_NAME):
    """The ID of the newest store with this name, or None."""
    stores, token = [], None
    while True:
        page = fga.list_stores({"name": name, "continuation_token": token} if token else {"name": name})
        stores += [st for st in page.stores if st.name == name]
        token = page.continuation_token
        if not token:
            break
    return max(stores, key=lambda st: st.created_at).id if stores else None


def seed(api_url=API_URL, name=STORE_NAME):
    """Create the store, write the model and the tuples. Returns (store_id, model_id, tuples).
    If any write fails the store is deleted, so a half-loaded store is never left behind."""
    tuples = build_tuples()
    model = json.loads((HERE / "model.json").read_text())
    with OpenFgaClient(ClientConfiguration(api_url=api_url)) as fga:
        store_id = fga.create_store(CreateStoreRequest(name=name)).id
        fga.set_store_id(store_id)
        try:
            model_id = fga.write_authorization_model(model).authorization_model_id
            fga.set_authorization_model_id(model_id)
            for i in range(0, len(tuples), MAX_PER_WRITE):
                chunk = [ClientTuple(user=u, relation=r, object=o) for u, r, o in tuples[i:i + MAX_PER_WRITE]]
                fga.write_tuples(chunk)  # one transaction per chunk; raises on any failure
        except Exception:
            fga.delete_store()
            raise
    return store_id, model_id, tuples


def delete_stores(api_url=API_URL, name=STORE_NAME):
    """Delete every store with this name. Returns how many."""
    n = 0
    with OpenFgaClient(ClientConfiguration(api_url=api_url)) as fga:
        while store_id := find_store(fga, name):
            fga.set_store_id(store_id)
            fga.delete_store()
            n += 1
    return n


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reset", action="store_true", help="delete the store first, then load it again")
    args = parser.parse_args()
    if args.reset:
        print(f"deleted {delete_stores()} store(s) named {STORE_NAME}")
    else:
        with OpenFgaClient(ClientConfiguration(api_url=API_URL)) as fga:
            if store_id := find_store(fga):
                print(f"store {STORE_NAME} exists ({store_id}): nothing to do. Use --reset to load it again.")
                return

    store_id, model_id, tuples = seed()
    print(f"store:  {STORE_NAME}  {store_id}")
    print(f"model:  {model_id}")
    print(f"tuples written: {len(tuples)}")
    for (obj_type, relation), n in sorted(Counter((o.split(":")[0], r) for _, r, o in tuples).items()):
        print(f"  {obj_type}#{relation}: {n}")
    print("\nThe API finds this store by name. Restart it after --reset, so it looks the store up again.")


if __name__ == "__main__":
    main()
