"""The database reads, against a throwaway Postgres loaded by data/load.py --no-embed.

Set TEST_DATABASE_URL to run them; skipped otherwise. They add rows to the agent tables.
"""
import os

import pytest
from psycopg.types.json import Jsonb

from src.config import Settings
from src.services import db, killswitch

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture(autouse=True)
def database(monkeypatch):
    monkeypatch.setattr(Settings, "DATABASE_URL", URL)


def test_alert_exists():
    assert db.alert_exists("AL-00215") and not db.alert_exists("AL-99999")


def test_latest_triage_with_actions():
    with db.connect() as conn:
        result = {"alert_id": "AL-00208", "investigator_id": "U-01", "draft": {"recommendation": "escalate"},
                  "unknown_citations": [], "usage": {"model": "m", "input_tokens": 1, "output_tokens": 2}}
        ids = [conn.execute("INSERT INTO agent.drafts (alert_id, investigator_id, result) VALUES (%s, %s, %s) RETURNING draft_id",
                            ("AL-00208", "U-01", Jsonb(result))).fetchone()[0] for _ in range(2)]
        for tool, tier in (("add_case_note", "out_of_the_loop"), ("escalate_alert", "on_the_loop")):
            conn.execute("INSERT INTO agent.tool_calls (alert_id, draft_id, investigator_id, tool, tier, outcome, details) "
                         "VALUES ('AL-00208', %s, 'U-01', %s, %s, 'done', '{}')", (ids[1], tool, tier))
    latest = db.latest_triage("AL-00208")
    assert latest["draft_id"] == ids[1] and latest["investigator_id"] == "U-01" and latest["created_at"].endswith("+04:00")
    assert [a["tool"] for a in latest["actions"]] == ["add_case_note", "escalate_alert"]
    assert db.latest_triage("AL-00252") is None or db.latest_triage("AL-00252")["alert_id"] == "AL-00252"


def test_kill_switch():
    with db.connect() as conn:
        conn.execute("INSERT INTO agent.kill_switch_events (action, by_user, reason) VALUES ('off', 'U-06', 'test')")
    assert killswitch.current()["reason"] == "test"
    with db.connect() as conn:
        conn.execute("INSERT INTO agent.kill_switch_events (action, by_user, reason) VALUES ('on', 'U-06', 'test done')")
    assert killswitch.current() is None
