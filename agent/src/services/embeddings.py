"""Policy search: embed the questions through the LiteLLM gateway, then find the closest policy sections.

The sections were embedded by data/load.py with input_type search_document. Questions use search_query,
the matching Cohere input type.
"""
import json

import httpx

from src.config import Settings


def embed(texts, input_type="search_query"):
    response = httpx.post(f"{Settings.LITELLM_URL}/v1/embeddings", timeout=60,
                          headers={"Authorization": f"Bearer {Settings.LITELLM_API_KEY}"},
                          json={"model": Settings.EMBED_MODEL, "input": texts, "input_type": input_type})
    response.raise_for_status()
    return [item["embedding"] for item in sorted(response.json()["data"], key=lambda item: item["index"])]


def search(conn, queries, k=4):
    """For each query, the k closest sections of the policies in force: (chunk_id, section_title, similarity)."""
    vectors = [json.dumps(v) for v in embed(queries)]
    return [conn.execute("""SELECT chunk_id, section_title, round((1 - (embedding <=> %s::vector))::numeric, 3)
                            FROM bank.policy_chunks WHERE effective_to IS NULL
                            ORDER BY embedding <=> %s::vector LIMIT %s""", (v, v, k)).fetchall() for v in vectors]
