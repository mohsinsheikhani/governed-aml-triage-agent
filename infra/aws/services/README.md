# Services stack

The system on ECS Fargate, in the private subnets of `../platform`: Temporal, OpenFGA, LiteLLM, Presidio,
the API and the agent's worker. Same image versions as `docker-compose.yml`. The API is reachable through an
Application Load Balancer, from one IP only. The agent's draft graph runs on Amazon Bedrock AgentCore Runtime,
in the same private subnets; the worker calls it for each draft.

It reads the platform's outputs (VPC, subnets, RDS, security groups) from `../platform/terraform.tfstate`
with `terraform_remote_state`, so apply the platform first.

## What it creates

| File | Resources |
|---|---|
| `ecr.tf` | ECR repositories `aml-triage-api`, `aml-triage-agent` (the worker), `aml-triage-agent-runtime` (the draft graph, ARM64), `aml-triage-init` |
| `cluster.tf` | ECS cluster `aml-triage`, Cloud Map namespace `aml-triage.local`, one log group per task (14 days) |
| `secrets.tf` | Secrets Manager: `aml-triage/litellm-master-key` and `aml-triage/litellm-agent-key` (the agent's virtual key) |
| `iam.tf` | The task execution role, and LiteLLM's task role (Bedrock, two models only) |
| `network.tf` | Security group for the tasks; rules that let the tasks into RDS and the bastion reach the services |
| `services.tf` | ECS services `temporal`, `openfga`, `litellm`, `presidio-analyzer`, `presidio-anonymizer` |
| `app.tf` | ECS services `api` and `worker`, from our own images |
| `alb.tf` | Load balancer for the API: HTTP on port 80 from `allowed_cidr` only, to the API on port 8000 |
| `tasks.tf` | One-shot task definitions `db-setup`, `openfga-migrate`, `init` |
| `agentcore.tf` | AgentCore Runtime `aml_triage_graph` (VPC mode), its execution role and security group, and the worker's task role (invoke this runtime only) |

Each service answers at `<name>.aml-triage.local` inside the VPC:

| Service | Port | Size (vCPU / GB) |
|---|---|---|
| `temporal` | 7233 gRPC, 7243 HTTP | 0.5 / 1 |
| `openfga` | 8080 HTTP, 8081 gRPC | 0.25 / 0.5 |
| `litellm` | 4000 | 0.5 / 2 |
| `presidio-analyzer` | 3000 | 0.5 / 2 |
| `presidio-anonymizer` | 3000 | 0.25 / 0.5 |
| `api` | 8000 | 0.25 / 0.5 |
| `worker` | none (polls Temporal queue `triage`) | 0.5 / 1 |

The draft graph is not an ECS service. It runs on AgentCore Runtime (`aml_triage_graph`), started per call, up to
2 vCPU / 8 GB per session. Its network interfaces sit in the private subnets (euc1-az2 and euc1-az3, both supported
by AgentCore).

Only the load balancer is public, in the public subnets, and it accepts HTTP only from `allowed_cidr` (your IP, `/32`).
The tasks have no public IPs. They go out through the platform's NAT gateway to pull images and call Bedrock.

## Design notes

- **Service discovery is Cloud Map DNS**, not ECS Service Connect. The one-shot tasks started with `aws ecs run-task`
  and the bastion must reach the services by name too. Service Connect names only resolve inside services that
  run its proxy.
- **Database password.** Every task reads the RDS-managed secret from `../platform` (JSON key `password`).
  RDS rotates it every 7 days. A running task keeps the old value, so after a rotation restart the services
  (see below) or new database connections fail.
- **TLS to RDS.** RDS Postgres 16 refuses plain connections, so every client uses TLS (`sslmode=require`,
  `SQL_TLS_ENABLED`). The RDS certificate is not checked against its CA.
- **LiteLLM config.** Fargate has no bind mounts. The task gets `infra/local/litellm/config.yaml` and
  `presidio-recognizers.json` as base64 environment variables and writes them to files at start. Change the local
  files and apply again to update it. It calls Bedrock with its task role: no AWS keys.
- **Temporal** writes an empty dynamic config file at start (compose mounts one). Its connection pools are smaller
  than the defaults, so `db.t4g.micro` has enough connections.
- **One task per service**, stopped before its replacement starts on a deploy. The API is down for about a minute on a deploy.
- **API and worker.** The API has no task role: it calls no AWS API. The worker's task role may only call
  `bedrock-agentcore:InvokeAgentRuntime` on `aml_triage_graph`. The worker makes no model call itself, so it gets
  neither LiteLLM key. Both read the database password from `PGPASSWORD`, so `DATABASE_URL` holds none.
- **Draft graph on AgentCore Runtime.** The worker's `write_draft` activity calls the runtime (`AGENT_RUNTIME_ARN`)
  with one session ID per alert. The runtime runs the graph up to the saved draft: Postgres, the policy search and
  the draft call through LiteLLM. The tools, the workflow and the approval wait stay in the worker. The runtime's
  security group allows out only LiteLLM (4000), RDS (5432) and HTTPS (443, AWS APIs through the NAT).
  Its execution role pulls the image, writes logs, and reads two secrets: the agent's virtual key and the database
  password. It has no Bedrock permission. AgentCore passes plain environment variables only, so the runtime reads
  the secrets itself at run time. It uses platform version V1 (container start per session); V2 restores a memory
  snapshot, which needs a snapshot-safe OpenSSL that the `python:3.14-slim` image does not have.
  Logs go to `/aws/bedrock-agentcore/runtimes/<runtime id>-DEFAULT` (`terraform output agent_runtime_log_group`).
  The worker opens a new connection to AgentCore for each draft. Its calls go out through the NAT gateway, which
  drops a connection idle for 350 s and resets it on reuse, so a reused connection failed the next triage
  with `ConnectionClosedError` before AgentCore received it.
- **Load balancer.** Plain HTTP, no domain: the API trusts the `X-Investigator-Id` header, so keep it to your own IP.
  Its idle timeout is 300 s, because `POST /alerts/{id}/triage` holds the connection until the draft is ready.
  The health check is `GET /openapi.json` (the API has no health route; compose uses the same check).
- **Langfuse is off on AWS** (`LANGFUSE_TRACING_ENABLED=false`, no keys). The agent runs untraced.
- One execution role serves every task. Each task definition asks only for the secrets it uses.

## Apply

The init image is built from the repo root and pushed to ECR. The services need their databases, so the first
apply starts no tasks (`service_count=0`).

```bash
cd infra/aws/services
cp terraform.tfvars.example terraform.tfvars     # same account_id as ../platform; allowed_cidr = your IP/32
terraform init
terraform apply -var service_count=0
```

Take the member account's credentials into the shell (see `../README.md`, "Load the data"), then push the init image:

```bash
REPO=$(terraform output -json ecr_repositories | jq -r '."aml-triage-init"')
aws ecr get-login-password --region eu-central-1 | docker login --username AWS --password-stdin "${REPO%%/*}"
docker build --platform linux/amd64 -f ../../local/init/Dockerfile -t "${REPO}:latest" ../../..
docker push "${REPO}:latest"
```

Create the databases and the schemas, then start the services:

```bash
NET=$(terraform output -raw run_task_network)
run_task() {   # run_task <task definition> [more run-task options]; prints the task ARN
  aws ecs run-task --cluster aml-triage --launch-type FARGATE --region eu-central-1 --network-configuration "$NET" \
    --query 'tasks[0].taskArn' --output text --task-definition "$@"
}
TASK=$(run_task aml-triage-db-setup)
aws ecs wait tasks-stopped --cluster aml-triage --tasks "$TASK" --region eu-central-1
TASK=$(run_task aml-triage-openfga-migrate)
aws ecs wait tasks-stopped --cluster aml-triage --tasks "$TASK" --region eu-central-1

terraform apply                                   # service_count=1
aws ecs wait services-stable --cluster aml-triage --region eu-central-1 \
  --services temporal openfga litellm presidio-analyzer presidio-anonymizer
```

This apply also starts the API and the worker. Push their images first (see "Deploy the API and the worker"), or their tasks fail until you do.

Then run init: it registers the agent's key in LiteLLM, loads the data if missing, seeds the OpenFGA store
`sadafa-bank` and registers the Temporal namespace `default`. Safe to rerun: each step skips what is done.

```bash
TASK=$(run_task aml-triage-init)
aws ecs wait tasks-stopped --cluster aml-triage --tasks "$TASK" --region eu-central-1
aws ecs describe-tasks --cluster aml-triage --tasks "$TASK" --region eu-central-1 --query 'tasks[0].containers[0].exitCode'
aws logs tail /ecs/aml-triage/init --since 10m --region eu-central-1
```

## Deploy the API, the worker and the draft graph

Build the images from the repo root and push them (member account credentials in the shell). The API and the
worker run as `linux/amd64`, like every task here. The draft graph runs on AgentCore Runtime as `linux/arm64`;
its Dockerfile stage builds on an x86 machine without emulation.

```bash
REG=$(terraform output -json ecr_repositories | jq -r '."aml-triage-api"'); REG=${REG%%/*}
aws ecr get-login-password --region eu-central-1 | docker login --username AWS --password-stdin "$REG"
docker build --platform linux/amd64 -f ../../../api/Dockerfile   -t "$REG/aml-triage-api:latest"   ../../..
docker build --platform linux/amd64 -f ../../../agent/Dockerfile -t "$REG/aml-triage-agent:latest" ../../..
docker build --platform linux/arm64 --target runtime -f ../../../agent/Dockerfile -t "$REG/aml-triage-agent-runtime:latest" ../../..
docker push "$REG/aml-triage-api:latest" && docker push "$REG/aml-triage-agent:latest" && docker push "$REG/aml-triage-agent-runtime:latest"
terraform apply                                   # first time: creates the load balancer, api, worker and the runtime
aws ecs wait services-stable --cluster aml-triage --services api worker --region eu-central-1
```

The runtime needs its image in ECR before Terraform can create it. On a first deploy, create the repository
first: `terraform apply -target='aws_ecr_repository.app["aml-triage-agent-runtime"]'`, then push, then apply.

After a new push with the same tag, restart the API or the worker: `aws ecs update-service --cluster aml-triage --service api --force-new-deployment` (same for `worker`).
For the runtime, run `terraform apply` again: it reads the image digest, so a new push makes a new runtime version.
The worker's log should say `worker on task queue 'triage'`: `aws logs tail /ecs/aml-triage/worker --since 10m --region eu-central-1`.
On each triage it logs `invoke AgentCore runtime for <alert>` and the answer time. The runtime logs the draft:
`aws logs tail $(terraform output -raw agent_runtime_log_group) --since 10m --region eu-central-1`.

## Test through the load balancer

The data, the OpenFGA store and the agent's key come from init. Triage Kavita's alert as U-03 (one LLM call, a
minute or two; Sonnet allows 10 requests a minute, so one alert at a time), then read the state:

```bash
API=$(terraform output -raw api_url)
curl -X POST $API/alerts/AL-00215/triage -H "X-Investigator-Id: U-03"
curl $API/alerts/AL-00215/workflow -H "X-Investigator-Id: U-03"
curl -o /dev/null -w '%{http_code}\n' $API/alerts/AL-00215/triage -H "X-Investigator-Id: U-01"   # 403: OpenFGA says no
```

If the draft asks for a close (`waiting_for_approval`), a second person decides it. U-04 is a senior investigator:

```bash
curl -X POST $API/alerts/AL-00215/approval -H "X-Investigator-Id: U-04" -H "Content-Type: application/json" \
  -d '{"approval_id": "<approval_id from the triage>", "decision": "approve", "comment": "checked"}'
```

If your IP changes, set `allowed_cidr` in `terraform.tfvars` and apply again.

## Check

The OpenFGA checks (nine, all should pass), with the init image:

```bash
run_task aml-triage-init \
  --overrides '{"containerOverrides":[{"name":"init","command":["python","/repo/infra/local/openfga/check.py"]}]}'
aws logs tail /ecs/aml-triage/init --since 5m --region eu-central-1
```

Health from the bastion, over Session Manager:

```bash
aws ssm send-command --instance-ids <bastion id> --document-name AWS-RunShellScript --region eu-central-1 \
  --parameters 'commands=["curl -s http://litellm.aml-triage.local:4000/health/liveliness","curl -s http://openfga.aml-triage.local:8080/healthz","curl -s http://temporal.aml-triage.local:7243/api/v1/namespaces/default"]'
```

## Restart a service

After the database password rotates, or to pick up a new image with the same tag:

```bash
aws ecs update-service --cluster aml-triage --service litellm --force-new-deployment --region eu-central-1
# also api and worker: they hold database connections too
```

## Destroy

Destroy this stack before `../platform`: it adds rules to the platform's security groups.

```bash
terraform destroy
```

The secrets have no recovery window and the ECR repositories are deleted with their images.
The databases this stack created on RDS (`litellm`, `openfga`, `temporal`, `temporal_visibility`) stay until
the platform is destroyed.
