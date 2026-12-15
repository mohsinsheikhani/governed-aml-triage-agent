# Dataset

Synthetic data for Sadafa Bank, a fictional UAE bank. No real people, accounts or transactions.
It holds the bank's customers, KYC profiles, accounts, transactions, the alerts raised by
transaction monitoring, past analyst decisions, cases, STRs, screening results, supporting
documents and the bank's AML policies.

## Files

- `bank/<table>.jsonl`: one file per table, one JSON row per line.
- `schema.sql`: the Postgres tables, in foreign-key order.
- `agent.sql`: the agent's own tables in the schema `agent`: drafts, case notes, escalations, close requests, tool calls and kill switch events.
- `policies/*.md`: the policy documents. Their sections are in `bank/policy_chunks.jsonl`.
- `answer_key/*.jsonl`: expected outcomes for the alerts, kept for evals. Not loaded into the database.
- `load.py`: loads everything into the Postgres schema `bank`, then creates the `agent` tables.

## Tables

| Table | Rows |
|---|---:|
| branches | 6 |
| users | 8 |
| user_branches | 31 |
| customers | 300 |
| user_conflicts | 2 |
| kyc_profiles | 344 |
| expected_activity | 1,806 |
| related_parties | 362 |
| accounts | 343 |
| transactions | 114,711 |
| monitoring_rules | 6 |
| alerts | 261 |
| alert_hits | 272 |
| alert_transactions | 4,158 |
| alert_decisions | 136 |
| cases | 31 |
| str_records | 20 |
| screening_results | 41 |
| supporting_documents | 1,390 |
| policy_chunks | 49 |

## Load

Needs Postgres with the pgvector extension. Copy `.env.example` to `.env` and fill it in, then:

```
uv run --env-file .env python data/load.py
```

This drops and rebuilds the schema `bank` in one transaction, so it is safe to rerun. It then
creates the `agent` tables if they are missing; the schema `agent` is never dropped, so saved drafts
and the decision log survive a reload. Last, it embeds the policy chunks through the LiteLLM gateway. Add `--no-embed` to skip that step.
