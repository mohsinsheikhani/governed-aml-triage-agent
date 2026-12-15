"""Which OpenFGA store and model the access check uses, with a fake OpenFGA client."""
from datetime import datetime
from types import SimpleNamespace as NS

import pytest

from src.config import Settings
from src.services import authz

OLD = NS(id="STORE-OLD", name="sadafa-bank", created_at=datetime(2026, 12, 1))
NEW = NS(id="STORE-NEW", name="sadafa-bank", created_at=datetime(2026, 12, 14))
OTHER = NS(id="STORE-OTHER", name="other", created_at=datetime(2026, 12, 15))


class FakeFga:
    stores = [OLD, NEW, OTHER]
    calls = []
    check_error = None

    def __init__(self, config):
        self.store_id = config.store_id
        self.model_id = config.authorization_model_id

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def list_stores(self, options):
        FakeFga.calls.append("list_stores")
        return NS(stores=[st for st in FakeFga.stores if st.name == options["name"]], continuation_token="")

    def set_store_id(self, store_id):
        self.store_id = store_id

    def read_latest_authorization_model(self):
        FakeFga.calls.append("read_latest_authorization_model")
        return NS(authorization_model=NS(id=f"MODEL-OF-{self.store_id}"))

    def check(self, request):
        FakeFga.calls.append(("check", self.store_id, self.model_id))
        if FakeFga.check_error:
            raise FakeFga.check_error
        return NS(allowed=request.user == "user:U-03")


@pytest.fixture
def fga(monkeypatch):
    FakeFga.stores, FakeFga.calls, FakeFga.check_error = [OLD, NEW, OTHER], [], None
    monkeypatch.setattr(authz, "OpenFgaClient", FakeFga)
    monkeypatch.setattr(authz, "_resolved", None)
    monkeypatch.setattr(Settings, "OPENFGA_STORE_ID", None)
    monkeypatch.setattr(Settings, "OPENFGA_MODEL_ID", None)
    monkeypatch.setattr(Settings, "OPENFGA_STORE_NAME", "sadafa-bank")
    return FakeFga


def test_finds_newest_store_by_name_once(fga):
    assert authz.can_view_case("U-03", "AL-00215") is True
    assert authz.can_view_case("U-01", "AL-00215") is False
    checks = [c for c in fga.calls if c[0] == "check"]
    assert checks == [("check", "STORE-NEW", "MODEL-OF-STORE-NEW")] * 2
    assert fga.calls.count("list_stores") == 1   # looked up once, then kept


def test_explicit_ids_win(fga, monkeypatch):
    monkeypatch.setattr(Settings, "OPENFGA_STORE_ID", "STORE-PINNED")
    monkeypatch.setattr(Settings, "OPENFGA_MODEL_ID", "MODEL-PINNED")
    assert authz.can_view_case("U-03", "AL-00215") is True
    assert fga.calls == [("check", "STORE-PINNED", "MODEL-PINNED")]


def test_no_store_fails_closed(fga):
    fga.stores = [OTHER]
    with pytest.raises(authz.AuthzUnavailable):
        authz.can_view_case("U-03", "AL-00215")
    assert authz._resolved is None
    fga.stores = [NEW]   # seeded later: the next request finds it
    assert authz.can_view_case("U-03", "AL-00215") is True


def test_reset_store_is_found_again(fga):
    assert authz.can_view_case("U-03", "AL-00215") is True
    fga.stores = [OLD]   # seed.py --reset: the store the API kept is gone, a newer one has another ID
    real_check = FakeFga.check

    def check(self, request):
        if self.store_id == "STORE-NEW":
            raise RuntimeError("store not found")
        return real_check(self, request)
    FakeFga.check = check
    try:
        assert authz.can_view_case("U-03", "AL-00215") is True
    finally:
        FakeFga.check = real_check
    assert authz._resolved == ("STORE-OLD", "MODEL-OF-STORE-OLD")


def test_failed_check_fails_closed_and_forgets_the_store(fga):
    assert authz.can_view_case("U-03", "AL-00215") is True
    fga.check_error = RuntimeError("connection refused")
    with pytest.raises(authz.AuthzUnavailable):
        authz.can_view_case("U-03", "AL-00215")
    assert authz._resolved is None
