# /// script
# requires-python = ">=3.14"
# dependencies = [
#     "openfga-sdk>=0.11.0",
# ]
# ///
"""Check that the OpenFGA model and tuples give the expected answers.

Run from the repo root: uv run --env-file .env infra/local/openfga/check.py
Finds the store by name (sadafa-bank) and uses its latest model, unless OPENFGA_STORE_ID and OPENFGA_MODEL_ID are set.
"""
import os
import sys

from openfga_sdk import ClientConfiguration
from openfga_sdk.client.models import ClientCheckRequest
from openfga_sdk.sync import OpenFgaClient

from seed import STORE_NAME, find_store

# (user, object, expected). AL-00215 is Kavita's alert: branch BR-06 (Ras Al Khaimah), assigned to U-03.
# AL-00003 is a Dubai alert (customer C-000233, branch BR-01), assigned to U-01.
CASES = [
    ("U-03", "document:AL-00215-kyc", True),    # assignee, and northern team covers Ras Al Khaimah
    ("U-01", "document:AL-00215-kyc", False),   # Dubai team, not assigned
    ("U-02", "document:AL-00215-kyc", False),   # Abu Dhabi team, not assigned
    ("U-01", "document:AL-00003-transactions", True),  # Dubai alert
    ("U-03", "document:AL-00003-transactions", False),
    ("U-01", "case_folder:AL-00003", True),
    ("U-04", "case_folder:AL-00215", True),    # approver: senior investigator, sees every case
    ("U-06", "document:AL-00252-kyc", True),   # approver: MLRO
    ("U-08", "case_folder:AL-00215", False),   # branch manager: not an approver, no team
]


def main():
    store_id, model_id = os.getenv("OPENFGA_STORE_ID"), os.getenv("OPENFGA_MODEL_ID")
    api_url = os.getenv("OPENFGA_API_URL", "http://127.0.0.1:8080")
    if not store_id or not model_id:
        with OpenFgaClient(ClientConfiguration(api_url=api_url)) as fga:
            store_id = find_store(fga)
            if not store_id:
                sys.exit(f"No OpenFGA store named {STORE_NAME}. Run seed.py, or docker compose up (the init service seeds it).")
            fga.set_store_id(store_id)
            model_id = fga.read_latest_authorization_model().authorization_model.id
    print(f"store {store_id}, model {model_id} at {api_url}")
    config = ClientConfiguration(api_url=api_url, store_id=store_id, authorization_model_id=model_id)
    failures = 0
    with OpenFgaClient(config) as fga:
        for user, obj, expected in CASES:
            allowed = fga.check(ClientCheckRequest(user=f"user:{user}", relation="can_view", object=obj)).allowed
            ok = allowed == expected
            failures += not ok
            print(f"{'PASS' if ok else 'FAIL'}  user:{user} can_view {obj} -> {'allowed' if allowed else 'denied'}")
    print(f"{len(CASES) - failures}/{len(CASES)} as expected")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
