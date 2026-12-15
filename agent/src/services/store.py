"""Saved drafts, in agent.drafts. Every run adds a row, so earlier drafts are kept.

The table is created by data/load.py (data/agent.sql), in its own schema because the loader rebuilds `bank`.
"""
from psycopg.types.json import Jsonb

# The saved result, with the columns the table adds.
RECORD = "result || jsonb_build_object('draft_id', draft_id, 'created_at', created_at, 'investigator_id', investigator_id)"


def save(conn, result):
    return conn.execute(f"INSERT INTO agent.drafts (alert_id, investigator_id, result) VALUES (%s, %s, %s) RETURNING {RECORD}",
                        (result["alert_id"], result.get("investigator_id"), Jsonb(result))).fetchone()[0]


def latest(conn, alert_id):
    row = conn.execute(f"SELECT {RECORD} FROM agent.drafts WHERE alert_id = %s ORDER BY draft_id DESC LIMIT 1", (alert_id,)).fetchone()
    return row and row[0]
