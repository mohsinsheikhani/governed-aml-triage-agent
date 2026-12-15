"""Read the kill switch. Switching it off and on is done by an administrator, not through the API."""
from src.services.db import connect

LAST_EVENT = "SELECT action, by_user, reason, at FROM agent.kill_switch_events ORDER BY event_id DESC LIMIT 1"


def current():
    """The last 'off' event if the switch is off now, else None."""
    with connect() as conn:
        row = conn.execute(LAST_EVENT).fetchone()
    if row and row[0] == "off":
        return {"by": row[1], "reason": row[2], "at": row[3].isoformat()}
    return None
