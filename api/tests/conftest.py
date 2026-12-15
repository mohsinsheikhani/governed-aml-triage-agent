"""Fakes for OpenFGA, the database and Temporal, so the routes run with no services and no LLM."""
import pytest
from fastapi.testclient import TestClient

from src.main import app
from src.services import authz, db, killswitch, workflows

ALERTS = {"AL-00215", "AL-00252", "AL-00208"}
ACCESS = {("U-03", "AL-00215"), ("U-03", "AL-00252"), ("U-04", "AL-00252")}


class FakeHandle:
    def __init__(self, id, update_error=None, query_error=None, status=None):
        self.id = id
        self.update_error = update_error
        self.query_error = query_error
        self.status = status or {}
        self.updates = []

    async def execute_update(self, name, arg, id=None):
        self.updates.append((name, arg, id))
        if self.update_error:
            raise self.update_error
        return {"tool": "close_alert", "outcome": "closed", "details": arg}

    async def query(self, name):
        if self.query_error:
            raise self.query_error
        return self.status


class FakeTemporal:
    def __init__(self):
        self.started = []
        self.start_error = None
        self.handle = FakeHandle("triage-AL-00252")

    async def start_workflow(self, name, arg, id, task_queue):
        if self.start_error:
            raise self.start_error
        self.started.append((name, arg, id, task_queue))
        return self.handle

    def get_workflow_handle(self, id):
        self.handle.id = id
        return self.handle


@pytest.fixture
def temporal(monkeypatch):
    fake = FakeTemporal()

    async def client():
        return fake
    monkeypatch.setattr(workflows, "client", client)
    return fake


@pytest.fixture
def api(monkeypatch, temporal):
    monkeypatch.setattr(db, "alert_exists", lambda alert_id: alert_id in ALERTS)
    monkeypatch.setattr(authz, "can_view_case", lambda user, alert_id: (user, alert_id) in ACCESS)
    monkeypatch.setattr(killswitch, "current", lambda: None)
    return TestClient(app)
