"""Reads from Postgres. The API writes nothing: the agent's tables are created by data/load.py (data/agent.sql)."""
import psycopg

from src.config import Settings

ALERT_EXISTS = "SELECT 1 FROM bank.alerts WHERE alert_id = %s"

# The saved result, with the columns the table adds.
LATEST_DRAFT = """
SELECT result || jsonb_build_object('draft_id', draft_id, 'created_at', created_at, 'investigator_id', investigator_id)
FROM agent.drafts WHERE alert_id = %s ORDER BY draft_id DESC LIMIT 1"""

TOOL_CALLS = """
SELECT jsonb_build_object('tool', tool, 'tier', tier, 'outcome', outcome, 'details', details)
FROM agent.tool_calls WHERE draft_id = %s ORDER BY call_id"""


def connect():
    return psycopg.connect(Settings.DATABASE_URL, options="-c timezone=Asia/Dubai")


def alert_exists(alert_id):
    with connect() as conn:
        return conn.execute(ALERT_EXISTS, (alert_id,)).fetchone() is not None


def latest_triage(alert_id):
    """The latest saved draft for the alert, with the tool calls made after it. None if there is no draft."""
    with connect() as conn:
        row = conn.execute(LATEST_DRAFT, (alert_id,)).fetchone()
        if row is None:
            return None
        draft = row[0]
        actions = [r[0] for r in conn.execute(TOOL_CALLS, (draft["draft_id"],))]
    return {**draft, "actions": actions}
