# AML alert triage agent

An AI agent that writes the first review of an anti-money-laundering (AML) transaction monitoring alert for
Sadafa Bank, a fictional bank in the UAE. A level 1 investigator reads the draft, checks the cited records and decides.
The agent recommends; it does not decide. Closing an alert waits for a second person to approve it.

Built with LangGraph on Amazon Bedrock AgentCore Runtime, Temporal for durable workflows and human approval,
OpenFGA for access checks, LiteLLM as the model gateway with Presidio PII masking, Postgres with pgvector for policy
retrieval (RAG), FastAPI, and Terraform on AWS in `eu-central-1`.

All data is synthetic: 300 customers, 114,711 transactions and 261 alerts. No real people, accounts or transactions.

## Goal

Banks use the same LLM stack as everyone else. What they add is control and evidence: where the data goes, who may see
a case, who approved an action, what the model saw, and how to stop it. This project builds that layer around one agent,
one control at a time: data residency, PII masking, a model gateway, access checks, human approval, decision logs and a
kill switch.

Evaluation is the next stage: an eval suite over the 125 open alerts, scored against the answer key. Until then, my
eval work is in [property-maintenance-agent](https://github.com/mohsinsheikhani/property-maintenance-agent).

![Architecture of the AML triage agent on AWS](docs/architecture.png)

## One alert, end to end

Alert AL-00215 fired on rule TM-003: Kavita Kurup, a retail sales associate earning AED 4,050 a month, received
AED 24,400 from seven people in ten days and sent most of it on. Investigator U-03 asks for a triage:

```bash
curl -X POST http://127.0.0.1:8000/alerts/AL-00215/triage -H "X-Investigator-Id: U-03"
```

1. The API asks OpenFGA whether U-03 `can_view` the alert's case folder. If OpenFGA does not answer, the API refuses.
2. The API starts `TriageWorkflow` in Temporal. The worker calls the draft graph on AgentCore Runtime.
3. The graph loads the alert, gathers the customer's KYC profile, transactions and documents, and finds the matching
   policy sections in pgvector.
4. It asks Claude Sonnet 4.6 (EU cross-region inference profile, so the data does not leave EU regions) for a draft through LiteLLM. Presidio masks names, IBANs, Emirates IDs and phone
   numbers before the prompt leaves for Bedrock.
5. The graph checks that every ID the draft cites exists in the evidence it was given, saves the draft,
   and runs the tool the draft recommends.

The response, shortened (one real run on 2026-12-15, 81 seconds):

```json
{
  "alert_id": "AL-00215",
  "draft": {
    "summary": "Rule TM-003 fired on 2026-11-18 because Kavita Kurup received AED 24,400 from seven personal senders ...",
    "evidence_for_concern": [
      {
        "statement": "30-day credits totalled AED 28,450, which is 6.1 times the KYC-expected monthly credit of AED 4,700 ...",
        "evidence_ids": ["COMPARISON-A-000142"]
      }
    ],
    "evidence_for_ordinary_explanation": [
      {
        "statement": "Three inbound credits carry 'rent' or 'for room' as the purpose text ...",
        "evidence_ids": ["T-0105964", "T-0106373", "T-0107083"]
      }
    ],
    "missing_information": ["Identity of and relationship to Noura Al Ghafri, and reason for AED 18,600 in transfers ..."],
    "policy_basis": [
      {
        "statement": "POL-TM-001-v2-s5 requires escalation because the activity is inconsistent with the low-risk salaried profile ...",
        "evidence_ids": ["POL-TM-001-v2-s5", "COMPARISON-A-000142", "COUNTERPARTIES-A-000142"]
      }
    ],
    "recommendation": "escalate"
  },
  "unknown_citations": [],
  "usage": {"model": "triage-draft", "input_tokens": 12118, "output_tokens": 9436},
  "actions": [
    {"tool": "add_case_note", "tier": "out_of_the_loop", "outcome": "done"},
    {"tool": "escalate_alert", "tier": "on_the_loop", "outcome": "done", "details": {"target_queue": "mlro_review"}}
  ],
  "state": "done"
}
```

The answer key for this alert says `escalate`, with the money mule typology. `unknown_citations` is empty, so every
ID in the draft points to a real record. At Claude Sonnet 4.6 list prices ($3 in, $15 out per million tokens)
this run cost about USD 0.18.

## Stack

| Part | Version | What it does here |
|---|---|---|
| Python, uv workspace | 3.14, uv 0.9 | `api`, `agent` and the local `init` service share one lock file |
| LangGraph | 1.3.3 | The draft graph: 7 nodes in a fixed order, step limit 8 |
| Amazon Bedrock AgentCore Runtime | | Runs the draft graph on AWS, in VPC mode, one session per call |
| Amazon Bedrock | | Claude Sonnet 4.6 (`eu.anthropic.claude-sonnet-4-6`) for drafts, Cohere Embed Multilingual v3 for policy embeddings |
| LiteLLM | v1.113.2 | The only path to Bedrock: virtual key, budget, rate limits, guardrails |
| Presidio | 2.2.361 | Masks 7 entity types before the prompt leaves, 4 of them custom UAE recognizers |
| Temporal | server 1.32.3, SDK 1.38.0 | `TriageWorkflow`: retries, pause and resume, waits up to 24 hours for a close approval |
| OpenFGA | v1.23.1 | Relationship-based access: who may see each alert's case folder, who may approve a close |
| Postgres, pgvector | 16 | Bank data (20 tables), agent tables (6), 1024-dimension policy embeddings |
| FastAPI | 0.168.0 | 4 endpoints. The API imports no agent code and reaches the agent only through Temporal |
| Langfuse | 5.3.0 | Optional tracing. Spans are masked before they leave the process |
| Terraform | AWS provider 6.75.0 | 3 stacks: organization, platform, services |
| AWS | | ECS Fargate, ALB, RDS, KMS, S3 Object Lock, Lambda, EventBridge Scheduler, Secrets Manager, Cloud Map, ECR, CloudTrail, Organizations SCP |
| pytest | 9.2.0 | `api`: 26 pass, 3 skipped; `agent`: 14 pass (run on 2026-12-15) |

## Controls

The agent drafts and a person decides. These are the parts that make that hold in code, not only in a policy document.

- **Kill switch.** One command records who stopped the agent and why, blocks its LiteLLM virtual key and pauses every
  running workflow. The API then answers 503 to new triage requests.
- **Tool tiers.** The model never calls tools: the `no-tools` guardrail in LiteLLM refuses any request that offers one.
  The graph picks the tool from the draft's recommendation and fills the arguments itself.
  `add_case_note` runs straight away, `escalate_alert` runs and is reviewed afterwards, `close_alert` waits for a
  senior approver who is not the investigator who asked (four eyes).
- **Decision log.** Every tool call, allowed or denied, is a row in `agent.tool_calls`.
- **Access checks fail closed.** If OpenFGA is down, the API answers 503 instead of letting the request through.
- **PII masking fails closed.** If Presidio is down, LiteLLM refuses the model call.
- **Spend limits.** The agent's virtual key allows 2 models, USD 10 per 30 days, 20 requests and 100,000 tokens a minute,
  2 at a time. LiteLLM makes no hidden retries.
- **Least privilege.** Only the LiteLLM task role may call Bedrock, and only those 2 models. The AgentCore runtime has
  no Bedrock permission. The worker may only invoke the runtime.
- **Data residency.** Everything runs in `eu-central-1`. The model uses the `eu.` inference profile, and an SCP denies
  Bedrock `global.*` inference profiles for the whole account.
- **Audit archive.** A Lambda exports each day's decisions to S3 with Object Lock in compliance mode, encrypted with KMS.
  An organization CloudTrail trail records API activity.

## Quick start

Needs Docker, and an AWS profile `default` with Bedrock access in `eu-central-1` (only the LiteLLM container reads it).

```bash
cp .env.example .env
sed -i "s/^LITELLM_API_KEY=.*/LITELLM_API_KEY=sk-$(openssl rand -hex 24)/" .env          # the agent's virtual key
echo "LITELLM_MASTER_KEY=sk-$(openssl rand -hex 24)" > infra/local/litellm/.env            # LiteLLM's admin key
docker compose up -d --build --wait
```

This starts Postgres, LiteLLM, Presidio, OpenFGA, Temporal, the API on port 8000 and the agent's worker. On the first
start the `init` service registers the virtual key, loads the data, embeds the 49 policy chunks and seeds OpenFGA.
Then run the `curl` above, and read the saved draft without another model call:

```bash
curl http://127.0.0.1:8000/alerts/AL-00215/triage -H "X-Investigator-Id: U-03"
```

Stop the agent:

```bash
docker compose run --rm killswitch off --by U-06 --reason "suspected prompt injection"
```

Run the tests from `api/` or `agent/` with `uv run pytest`.

## Deploy to AWS

Three Terraform stacks, applied in order. State stays local.

| Stack | What it creates |
|---|---|
| `infra/aws/organization` | Member account, an SCP that denies Bedrock global inference, organization CloudTrail |
| `infra/aws/platform` | VPC with one NAT gateway, private RDS Postgres with IAM auth, KMS key, Object Lock archive, daily export Lambda, Session Manager bastion |
| `infra/aws/services` | ECS Fargate services (Temporal, OpenFGA, LiteLLM, Presidio, API, worker), the draft graph on AgentCore Runtime, an ALB open to one IP |

Setup steps, data loading and teardown are in [infra/aws/README.md](infra/aws/README.md).

## Data

The bank, its customers and its records are invented. The dataset has 300 customers, 343 accounts, 114,711
transactions, 261 alerts, 1,390 supporting documents and 9 policy documents split into 49 chunks. An answer key gives the
expected recommendation for each alert: 136 past alerts with decisions and 125 open alerts.
See [data/README.md](data/README.md).

## Limitations

- No login. The API trusts the `X-Investigator-Id` header, which is why the AWS load balancer accepts one IP only.
- The load balancer serves plain HTTP on port 80. There is no HTTPS yet.
- Object Lock keeps records for 1 day in this demo, so the stack can be destroyed. A bank would keep them for 5 years (1,825 days).
- No eval suite yet.
- One NAT gateway in one availability zone, to keep the cost down.
- The graph is a fixed sequence of steps. The model writes the draft; it does not choose what to look up.

## Repository layout

| Folder | What it holds |
|---|---|
| [`data/`](data/README.md) | Synthetic bank data, Postgres schema, agent tables, answer key, loader |
| [`api/`](api/README.md) | FastAPI service: access checks, starts the triage workflow, takes approvals |
| [`agent/`](agent/README.md) | LangGraph draft graph, Temporal workflow and worker, AgentCore entry point, kill switch |
| [`infra/local/`](infra/local/README.md) | Config for the local stack: LiteLLM, Presidio, OpenFGA, Temporal, `init` |
| [`infra/aws/`](infra/aws/README.md) | Terraform for AWS |
| `docs/` | Architecture diagram |

## License

MIT. See [LICENSE](LICENSE).
