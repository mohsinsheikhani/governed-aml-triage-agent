"""Ask OpenFGA whether an investigator may open an alert's case folder.

Which store and model to ask: OPENFGA_STORE_ID and OPENFGA_MODEL_ID if both are set. Otherwise the newest store
named OPENFGA_STORE_NAME (sadafa-bank, made by infra/local/openfga/seed.py) and its latest model, looked up once
and kept. If a check against it fails, the lookup is done again once (the store may have been reset).
If there is still no answer, nothing is kept and the check fails closed.
"""
from openfga_sdk import ClientConfiguration
from openfga_sdk.client.models import ClientCheckRequest
from openfga_sdk.sync import OpenFgaClient

from src.config import Settings

_resolved = None   # (store_id, model_id) found by name


class AuthzUnavailable(Exception):
    """OpenFGA could not answer. Callers must treat this as a refusal (fail closed)."""


def _find_store(fga, name):
    """The ID of the newest store with this name. Raises LookupError if there is none."""
    stores, token = [], None
    while True:
        page = fga.list_stores({"name": name, "continuation_token": token} if token else {"name": name})
        stores += [st for st in page.stores if st.name == name]
        token = page.continuation_token
        if not token:
            break
    if not stores:
        raise LookupError(f"no OpenFGA store named {name!r}")
    return max(stores, key=lambda st: st.created_at).id


def store_and_model():
    """(store_id, model_id) to check against. Explicit settings win; else look up by name, once."""
    global _resolved
    if Settings.OPENFGA_STORE_ID and Settings.OPENFGA_MODEL_ID:
        return Settings.OPENFGA_STORE_ID, Settings.OPENFGA_MODEL_ID
    if _resolved is None:
        with OpenFgaClient(ClientConfiguration(api_url=Settings.OPENFGA_API_URL)) as fga:
            store_id = _find_store(fga, Settings.OPENFGA_STORE_NAME)
            fga.set_store_id(store_id)
            model_id = fga.read_latest_authorization_model().authorization_model.id
        _resolved = (store_id, model_id)
    return _resolved


def _check(investigator_id, alert_id):
    store_id, model_id = store_and_model()
    config = ClientConfiguration(api_url=Settings.OPENFGA_API_URL, store_id=store_id, authorization_model_id=model_id)
    with OpenFgaClient(config) as fga:
        answer = fga.check(ClientCheckRequest(user=f"user:{investigator_id}", relation="can_view",
                                              object=f"case_folder:{alert_id}"))
    return bool(answer.allowed)


def can_view_case(investigator_id, alert_id):
    """True if user:<investigator_id> can_view case_folder:<alert_id>."""
    global _resolved
    try:
        try:
            return _check(investigator_id, alert_id)
        except Exception:
            if _resolved is None:
                raise
            _resolved = None   # the store found by name may have been reset: look it up again, once
            return _check(investigator_id, alert_id)
    except Exception as e:   # unreachable, no such store, missing model: no answer means no access
        _resolved = None
        raise AuthzUnavailable(f"The access check service is unavailable ({type(e).__name__}).") from e
