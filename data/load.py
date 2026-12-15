"""Load the synthetic Sadafa Bank dataset into Postgres, then embed the policy chunks.

Run: uv run --env-file .env python data/load.py [--no-embed]

The schema `bank` is dropped and rebuilt in one transaction, so the script can be rerun.
Then the agent's tables (agent.sql) are created if missing. The schema `agent` is never dropped.
data/answer_key is not loaded: it holds expected outcomes for evals.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

import httpx
import psycopg

DATA = Path(__file__).parent
SCHEMA = (DATA / "schema.sql").read_text()
AGENT_SCHEMA = (DATA / "agent.sql").read_text()
# schema.sql creates tables in foreign-key order, so load them in the same order.
TABLES = re.findall(r"^CREATE TABLE (\w+)", SCHEMA, re.MULTILINE)


def load(conn):
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.execute("DROP SCHEMA IF EXISTS bank CASCADE")
    conn.execute("CREATE SCHEMA bank")
    conn.execute("SET search_path TO bank, public")   # public holds the vector type
    conn.execute(SCHEMA)
    for table in TABLES:
        lines = (DATA / "bank" / f"{table}.jsonl").read_text().splitlines()
        rows = "[" + ",".join(line for line in lines if line.strip()) + "]"
        # Map each JSON object onto the table's columns by name.
        conn.execute(f"INSERT INTO {table} SELECT * FROM jsonb_populate_recordset(NULL::{table}, %s::jsonb)", (rows,))
        print(f"{table:22}{conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]:>8}")
    conn.execute(AGENT_SCHEMA)   # no foreign keys into `bank`, so the drop above never touches these tables


def embed(texts):
    """Embed policy text through the LiteLLM gateway."""
    response = httpx.post(
        f"{os.getenv('LITELLM_URL', 'http://127.0.0.1:4000')}/v1/embeddings",
        headers={"Authorization": f"Bearer {os.getenv('LITELLM_API_KEY')}"},
        json={"model": os.getenv("EMBED_MODEL", "policy-embed"), "input": texts, "input_type": "search_document"},
        timeout=60,
    )
    response.raise_for_status()
    return [item["embedding"] for item in sorted(response.json()["data"], key=lambda item: item["index"])]


def embed_policies(conn):
    rows = conn.execute("SELECT chunk_id, doc_title, section_title, text FROM bank.policy_chunks "
                        "WHERE embedding IS NULL ORDER BY chunk_id").fetchall()
    for i in range(0, len(rows), 90):   # the model takes at most 96 texts per call
        batch = rows[i:i + 90]
        vectors = embed([f"{doc} - {section}\n{text}" for _, doc, section, text in batch])
        for (chunk_id, *_), vector in zip(batch, vectors, strict=True):
            conn.execute("UPDATE bank.policy_chunks SET embedding = %s::vector WHERE chunk_id = %s",
                         (json.dumps(vector), chunk_id))
    print(f"policy chunks embedded: {len(rows)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-embed", action="store_true", help="skip embedding the policy chunks")
    args = parser.parse_args()
    url = os.getenv("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
    with psycopg.connect(url) as conn:   # one transaction, committed on success
        load(conn)
    if not args.no_embed:
        with psycopg.connect(url) as conn:
            embed_policies(conn)


if __name__ == "__main__":
    main()
