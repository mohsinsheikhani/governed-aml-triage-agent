"""Collect everything the bank holds about one alert. Plain SQL, no LLM.

Every item has an ID, so the draft can cite it and the citations can be checked.
The API checks the investigator may view the case folder before a run; items are not filtered one by one.
Names and accounts are masked when the prompt is built (src/graph/draft.py, src/privacy/pseudonyms.py).
"""
from src.services.embeddings import search

ALERT = """
SELECT to_jsonb(a) || jsonb_build_object('rules', (
    SELECT jsonb_agg(to_jsonb(h) - 'alert_id' || jsonb_build_object('name', r.name, 'logic', r.logic, 'parameters', r.parameters) ORDER BY h.rule_id)
    FROM bank.alert_hits h JOIN bank.monitoring_rules r ON (r.rule_id, r.version) = (h.rule_id, h.rule_version)
    WHERE h.alert_id = a.alert_id))
FROM bank.alerts a WHERE alert_id = %(alert_id)s"""

# type -> query returning (ID, record)
QUERIES = {
    "customer": """
        SELECT customer_id, to_jsonb(c) FROM bank.customers c WHERE customer_id = %(customer_id)s""",
    "kyc_profile": """
        SELECT profile_id, to_jsonb(p) || jsonb_build_object('expected_activity', (
            SELECT jsonb_agg(to_jsonb(e) - 'profile_id') FROM bank.expected_activity e WHERE e.profile_id = p.profile_id))
        FROM bank.kyc_profiles p
        WHERE customer_id = %(customer_id)s AND valid_from <= %(created_at)s::timestamptz::date
          AND (valid_to IS NULL OR valid_to >= %(created_at)s::timestamptz::date)""",
    "related_party": """
        SELECT party_id, to_jsonb(r) FROM bank.related_parties r WHERE customer_id = %(customer_id)s ORDER BY 1""",
    "account": """
        SELECT account_id, to_jsonb(a) FROM bank.accounts a WHERE customer_id = %(customer_id)s ORDER BY 1""",
    # every transaction from the start of the alert window to a few days after it
    "transaction": """
        SELECT t.transaction_id, jsonb_strip_nulls(to_jsonb(t) - 'currency' - 'amount') || jsonb_build_object('triggered_alert', EXISTS (
            SELECT 1 FROM bank.alert_transactions x WHERE x.alert_id = %(alert_id)s AND x.transaction_id = t.transaction_id))
        FROM bank.transactions t JOIN bank.accounts a USING (account_id)
        WHERE a.customer_id = %(customer_id)s
          AND t.booked_at >= %(window_start)s::date AND t.booked_at < %(window_end)s::date + 6
        ORDER BY t.booked_at""",
    # the whole year, added up by the database so the LLM does no arithmetic
    "monthly_totals": """
        SELECT 'MONTHLY-' || account_id, jsonb_agg(jsonb_build_array(month, direction, channel, n, total) ORDER BY month, direction, channel)
        FROM (SELECT account_id, to_char(booked_at, 'YYYY-MM') AS month, direction, channel, count(*) AS n, sum(amount_aed) AS total
              FROM bank.transactions JOIN bank.accounts USING (account_id)
              WHERE customer_id = %(customer_id)s GROUP BY 1, 2, 3, 4) m
        GROUP BY account_id ORDER BY 1""",
    # expected and actual side by side, with the ratios worked out
    "comparison": """
        WITH p AS (SELECT profile_id, annual_income_or_turnover_aed / 12 AS income FROM bank.kyc_profiles
                   WHERE customer_id = %(customer_id)s AND valid_from <= %(created_at)s::timestamptz::date
                     AND (valid_to IS NULL OR valid_to >= %(created_at)s::timestamptz::date)),
        e AS (SELECT direction, channel, sum(monthly_amount_aed) AS expected
              FROM bank.expected_activity JOIN p USING (profile_id) GROUP BY GROUPING SETS ((direction, channel), (direction))),
        t AS (SELECT account_id, direction, channel, sum(amount_aed) AS actual
              FROM bank.transactions JOIN bank.accounts USING (account_id)
              WHERE customer_id = %(customer_id)s AND account_type = 'current'
                AND booked_at >= %(window_end)s::date - 29 AND booked_at < %(window_end)s::date + 1
              GROUP BY GROUPING SETS ((account_id, direction, channel), (account_id, direction)))
        SELECT 'COMPARISON-' || account_id, jsonb_build_object(
            'period', '30 days ending ' || %(window_end)s::text,
            'rows', jsonb_agg(jsonb_strip_nulls(jsonb_build_object(
                'direction', t.direction, 'channel', coalesce(t.channel, 'all channels'), 'actual_aed', actual,
                'expected_monthly_aed', coalesce(expected, 0), 'times_expected', round(actual / nullif(expected, 0), 1),
                'declared_monthly_income_or_turnover_aed', CASE WHEN t.direction = 'credit' AND t.channel IS NULL THEN round(income, 2) END,
                'times_declared_income_or_turnover', CASE WHEN t.direction = 'credit' AND t.channel IS NULL THEN round(actual / nullif(income, 0), 1) END
            )) ORDER BY t.direction, t.channel NULLS FIRST))
        FROM t CROSS JOIN p LEFT JOIN e ON e.direction = t.direction AND e.channel IS NOT DISTINCT FROM t.channel
        GROUP BY account_id""",
    "counterparty_totals": """
        SELECT 'COUNTERPARTIES-' || account_id, jsonb_agg(jsonb_build_array(name, direction, first, last, months, n, low, high, total) ORDER BY total DESC)
        FROM (SELECT account_id, counterparty_name AS name, counterparty_account, direction, min(booked_at)::date AS first, max(booked_at)::date AS last,
                     count(DISTINCT to_char(booked_at, 'YYYY-MM')) AS months, count(*) AS n,
                     min(amount_aed) AS low, max(amount_aed) AS high, sum(amount_aed) AS total
              FROM bank.transactions JOIN bank.accounts USING (account_id)
              WHERE customer_id = %(customer_id)s AND counterparty_name IS NOT NULL GROUP BY 1, 2, 3, 4) c
        GROUP BY account_id ORDER BY 1""",
    "document": """
        SELECT document_id, to_jsonb(d) FROM bank.supporting_documents d WHERE customer_id = %(customer_id)s ORDER BY received_at""",
    "earlier_alert": """
        SELECT a.alert_id, to_jsonb(a) || jsonb_build_object(
            'rules', (SELECT jsonb_agg(h.rule_id) FROM bank.alert_hits h WHERE h.alert_id = a.alert_id),
            'decisions', (SELECT jsonb_agg(to_jsonb(d) - 'alert_id') FROM bank.alert_decisions d WHERE d.alert_id = a.alert_id))
        FROM bank.alerts a
        WHERE customer_id = %(customer_id)s AND created_at < %(created_at)s::timestamptz ORDER BY created_at""",
    "case": """
        SELECT case_id, to_jsonb(c) FROM bank.cases c
        WHERE customer_id = %(customer_id)s AND opened_at < %(created_at)s::timestamptz ORDER BY opened_at""",
    "str": """
        SELECT str_id, to_jsonb(s) FROM bank.str_records s
        WHERE customer_id = %(customer_id)s AND filed_at < %(created_at)s::timestamptz ORDER BY filed_at""",
    "screening": """
        SELECT screening_id, to_jsonb(s) FROM bank.screening_results s WHERE customer_id = %(customer_id)s ORDER BY screened_at""",
}


def load_alert(conn, alert_id):
    row = conn.execute(ALERT, {"alert_id": alert_id}).fetchone()
    if row is None:
        raise LookupError(f"no alert {alert_id}")
    return row[0]


def gather(conn, alert):
    params = {
        "alert_id": alert["alert_id"],
        "customer_id": alert["customer_id"],
        "created_at": alert["created_at"],
        "window_start": min(r["window_start"] for r in alert["rules"]),
        "window_end": max(r["window_end"] for r in alert["rules"]),
    }
    return [{"id": i, "type": kind, "data": data}
            for kind, sql in QUERIES.items() for i, data in conn.execute(sql, params).fetchall()]


def find_policies(conn, alert, evidence):
    """The triage standard applies to every alert, so it is always included. The rest is searched for."""
    moves = sorted((e["data"] for e in evidence if e["type"] == "transaction"), key=lambda t: -t["amount_aed"])
    purposes = list(dict.fromkeys(f"{t['direction']} by {t['channel']}: {t['purpose_text']}" for t in moves))[:8]
    profile = next(e["data"] for e in evidence if e["type"] == "kyc_profile")
    customer = f"{profile['business_activity'] or profile['occupation']}. {profile['source_of_funds']}"
    rules = [f"{r['name']}. {r['logic']}" for r in alert["rules"]]
    queries = rules + ["; ".join(purposes)] + [f"{r['name']}. Customer: {customer}" for r in alert["rules"]]
    ids = {chunk_id for found in search(conn, queries) for chunk_id, *_ in found}
    rows = conn.execute("""SELECT chunk_id, doc_title, section_title, text FROM bank.policy_chunks
                           WHERE chunk_id = ANY(%s) OR (doc_id = 'POL-TM-001' AND effective_to IS NULL)
                           ORDER BY chunk_id""", (list(ids),)).fetchall()
    return [{"id": i, "type": "policy", "data": {"document": doc, "section": sec, "text": text}} for i, doc, sec, text in rows]
