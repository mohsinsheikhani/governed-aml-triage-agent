# AWS

Terraform for running the triage agent on AWS, in `eu-central-1`. Three stacks, applied in order:

| Stack | Runs in | What it creates |
|---|---|---|
| `organization/` | The management account (profile `default`) | OU `aml-triage`, member account `aml-triage`, an SCP that denies Bedrock `global.*` inference on the OU, and an organization CloudTrail trail with its S3 bucket |
| `platform/` | The member account, through `OrganizationAccountAccessRole` | VPC with one NAT gateway, private RDS Postgres, KMS key, Object Lock decision archive, daily export Lambda, bastion for Session Manager |
| `services/` | The member account, through `OrganizationAccountAccessRole` | ECS Fargate cluster with Temporal, OpenFGA, LiteLLM, Presidio, the API and the agent's worker; the agent's draft graph on Amazon Bedrock AgentCore Runtime (VPC mode); a load balancer for the API, open to one IP; Cloud Map names, ECR repositories, Secrets Manager keys, one-shot setup tasks. See [services/README.md](services/README.md) |

All use the AWS profile `default` and tag every resource `Project = aml-triage`. State is local and ignored by git,
like `terraform.tfvars`. The lock files `.terraform.lock.hcl` are committed.

## Network

| Subnet | In it | Internet |
|---|---|---|
| Public (2 AZs) | The bastion, with a public IP; the API's load balancer | Through the internet gateway |
| Private (2 AZs) | RDS, the export Lambda, the ECS tasks, the AgentCore Runtime network interfaces | Outbound only, through one NAT gateway in the first AZ. S3 through the gateway endpoint |

The NAT gateway lets the ECS tasks pull public images (ghcr, mcr, Docker Hub) and call Bedrock. Nothing on the
internet can open a connection in. It is a single NAT, to keep the cost down: if its AZ fails, the private subnets
lose the internet. The database accepts port 5432 only from three security groups: the bastion's, the export
Lambda's and the ECS tasks' (added by `services/`). The bastion has no inbound rules and no SSH key: you reach it with Session Manager.

## Database password

RDS creates the master password itself and keeps it in Secrets Manager, encrypted with the stack's KMS key
(`manage_master_user_password`). It never appears in Terraform state or outputs. RDS rotates it every 7 days,
so read it when you need it. The export Lambda does not use it: it logs in as `archiver` with an IAM token.

## Before the first apply

Once per organization, in the management account, let CloudTrail create organization trails:

```bash
aws organizations enable-aws-service-access --service-principal cloudtrail.amazonaws.com --profile default
```

Install the [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html)
for the AWS CLI, and `jq`.

## Apply

From the repo root:

```bash
# 1. Organization: account, SCP, trail
cd infra/aws/organization
cp terraform.tfvars.example terraform.tfvars        # set account_email: an address no other AWS account uses
terraform init
terraform apply
terraform output -raw account_id

# 2. Platform, in the new account
cd ../platform
cp terraform.tfvars.example terraform.tfvars        # set account_id from step 1
./lambda/build.sh                                   # packages the export Lambda into build/
terraform init
terraform apply
```

A new account can take a few minutes before every service accepts calls. If the platform apply fails on that, run it again.

Then the services stack: [services/README.md](services/README.md) has the steps (first apply, push the init image,
the `aws ecs run-task` setup tasks, second apply, init).

Once per account, accept the Bedrock model agreements, so LiteLLM's task role can call the models without
AWS Marketplace permissions (with the member account's credentials, see below):

```bash
for m in anthropic.claude-sonnet-4-6 cohere.embed-multilingual-v3; do
  tok=$(aws bedrock list-foundation-model-agreement-offers --model-id $m --region eu-central-1 --query 'offers[0].offerToken' --output text)
  aws bedrock create-foundation-model-agreement --model-id $m --offer-token "$tok" --region eu-central-1
done
```

A new account can start with Bedrock quotas of 0 for these models (calls fail with `429 Too many tokens`).
Check them, and ask for an increase in Service Quotas if they are 0:

```bash
aws service-quotas list-service-quotas --service-code bedrock --region eu-central-1 \
  --query 'Quotas[?contains(QuotaName,`Sonnet 4.6`) || contains(QuotaName,`Embed Multilingual`)].[QuotaName,Value]' --output text
```

## Load the data

The commands below run in the member account. `--profile default` would point at the management account, so take
the role's credentials into this shell first (they last one hour):

```bash
ROLE=$(terraform -chdir=infra/aws/platform output -raw access_role_arn)
export $(aws sts assume-role --role-arn "$ROLE" --role-session-name aml-triage --profile default \
  --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' --output text \
  | awk '{print "AWS_ACCESS_KEY_ID="$1, "AWS_SECRET_ACCESS_KEY="$2, "AWS_SESSION_TOKEN="$3}')
```

Open the tunnel in its own terminal (same credentials). It forwards `localhost:15432` to the database through the bastion.
It uses 15432 so the local `db` can keep 5432: the local LiteLLM needs it to embed the policy chunks.

```bash
$(terraform -chdir=infra/aws/platform output -raw port_forward_command)
# aws ssm start-session --target <bastion id> --document-name AWS-StartPortForwardingSessionToRemoteHost \
#   --parameters host=<rds endpoint>,portNumber=5432,localPortNumber=15432 --region eu-central-1
```

Read the password and point `DATABASE_URL` at the tunnel, in `.env`:

```bash
eval "$(terraform -chdir=infra/aws/platform output -raw db_password_command)"   # prints the password
# DATABASE_URL=postgresql://aml:<password>@localhost:15432/aml?sslmode=require
```

Then load the data, and create the read-only `archiver` user for the export Lambda:

```bash
uv run --env-file .env python data/load.py                            # add --no-embed if LiteLLM is not running
psql "postgresql://aml:<password>@localhost:15432/aml?sslmode=require" -f infra/aws/platform/archiver.sql
```

## Decision archive

Every day at 00:15 bank time (`Asia/Dubai`), EventBridge Scheduler runs the export Lambda. It reads the day's rows
from `agent.drafts` and writes `decisions/YYYY-MM-DD.jsonl` to the archive bucket, encrypted with the KMS key and
locked in Object Lock compliance mode for `lock_days` (default 1). To export one day by hand:

```bash
aws lambda invoke --function-name aml-triage-export --payload '{"date":"2026-12-14"}' \
  --cli-binary-format raw-in-base64-out --region eu-central-1 /dev/stdout
```

## Destroy

Services first, then platform, then the organization. The services stack adds rules to the platform's security
groups, so destroying the platform first fails. Three things can block the rest:

- **The archive bucket.** No one can delete a locked file before its retention ends, not even the root user,
  and `terraform destroy` fails while one is still locked. Wait `lock_days` after the last export, then destroy:
  `force_destroy` empties the bucket once the locks have ended.
- **The trail bucket.** It is versioned, so `force_destroy` is set to let Terraform empty it.
- **The OU.** Destroying the account closes it, but a closed account stays in the organization as `SUSPENDED` for
  90 days, and the OU cannot be deleted while it holds one. Move it to the root, then run destroy again:

  ```bash
  aws organizations move-account --account-id <id> --source-parent-id <ou id> --destination-parent-id <root id> --profile default
  ```
