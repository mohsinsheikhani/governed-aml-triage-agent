# The draft graph on Amazon Bedrock AgentCore Runtime. The worker (app.tf) stays on ECS, because it must poll the
# Temporal queue all the time; its write_draft activity calls this runtime with InvokeAgentRuntime instead of running
# the graph itself (agent/src/services/agent_runtime.py). The runtime's code is agent/src/runtime.py.
#
# The runtime reaches only LiteLLM (port 4000) and Postgres (5432) inside the VPC, and AWS APIs on 443 through the
# NAT (Secrets Manager; ECR and logs are used by AgentCore itself). It holds the agent's virtual key, never the
# master key, and has no Bedrock permission: model calls go through LiteLLM, as before.

locals {
  # Names may hold letters, digits and underscores only.
  runtime_name  = "aml_triage_graph"
  runtime_image = "${aws_ecr_repository.app["aml-triage-agent-runtime"].repository_url}:${var.runtime_image_tag}"
}

# Execution role: AgentCore assumes it to pull the image, write logs, and run the agent's code.
resource "aws_iam_role" "runtime" {
  name = "aml-triage-agent-runtime"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "bedrock-agentcore.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = {
        StringEquals = { "aws:SourceAccount" = var.account_id }
        ArnLike      = { "aws:SourceArn" = "arn:aws:bedrock-agentcore:${local.region}:${var.account_id}:*" }
      }
    }]
  })
}

resource "aws_iam_role_policy" "runtime" {
  role = aws_iam_role.runtime.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
        Resource = aws_ecr_repository.app["aml-triage-agent-runtime"].arn
      },
      {
        Effect   = "Allow"
        Action   = "ecr:GetAuthorizationToken"
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogGroup", "logs:DescribeLogStreams", "logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "arn:aws:logs:${local.region}:${var.account_id}:log-group:/aws/bedrock-agentcore/runtimes/*"
      },
      {
        Effect   = "Allow"
        Action   = "logs:DescribeLogGroups"
        Resource = "arn:aws:logs:${local.region}:${var.account_id}:log-group:*"
      },
      {
        # The agent's virtual key and the database password. Not the master key.
        Effect   = "Allow"
        Action   = "secretsmanager:GetSecretValue"
        Resource = [aws_secretsmanager_secret.agent_key.arn, local.platform.db_secret_arn]
      },
      {
        # The RDS secret is encrypted with the platform's KMS key.
        Effect   = "Allow"
        Action   = "kms:Decrypt"
        Resource = local.platform.kms_key_arn
      },
    ]
  })
}

# The runtime's network interfaces in the private subnets. Outbound only.
resource "aws_security_group" "runtime" {
  name        = "aml-triage-agent-runtime"
  description = "AgentCore Runtime: LiteLLM, Postgres, and AWS APIs through the NAT"
  vpc_id      = local.platform.vpc_id
}

resource "aws_vpc_security_group_egress_rule" "runtime_to_litellm" {
  security_group_id            = aws_security_group.runtime.id
  description                  = "To LiteLLM"
  ip_protocol                  = "tcp"
  from_port                    = 4000
  to_port                      = 4000
  referenced_security_group_id = aws_security_group.tasks.id
}

resource "aws_vpc_security_group_egress_rule" "runtime_to_db" {
  security_group_id            = aws_security_group.runtime.id
  description                  = "To RDS"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = local.platform.db_security_group_id
}

resource "aws_vpc_security_group_egress_rule" "runtime_https" {
  security_group_id = aws_security_group.runtime.id
  description       = "AWS APIs (Secrets Manager) through the NAT"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0"
}

resource "aws_vpc_security_group_ingress_rule" "litellm_from_runtime" {
  security_group_id            = aws_security_group.tasks.id
  description                  = "AgentCore Runtime to LiteLLM"
  ip_protocol                  = "tcp"
  from_port                    = 4000
  to_port                      = 4000
  referenced_security_group_id = aws_security_group.runtime.id
}

resource "aws_vpc_security_group_ingress_rule" "db_from_runtime" {
  security_group_id            = local.platform.db_security_group_id
  description                  = "AgentCore Runtime"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = aws_security_group.runtime.id
}

resource "aws_bedrockagentcore_agent_runtime" "graph" {
  agent_runtime_name = local.runtime_name
  description        = "The triage draft graph: evidence, policies, one LLM call through LiteLLM, saved draft"
  role_arn           = aws_iam_role.runtime.arn
  # V1 starts the container for each session. V2 restores a memory snapshot instead, which needs a
  # snapshot-safe OpenSSL for the TLS to RDS and AWS; the python:3.14-slim image does not have one.
  platform_version = "V1"

  agent_runtime_artifact {
    container_configuration {
      container_uri = local.runtime_image # ARM64
    }
  }

  network_configuration {
    network_mode = "VPC"
    network_mode_config {
      subnets         = local.platform.private_subnet_ids # euc1-az2 and euc1-az3, both supported
      security_groups = [aws_security_group.runtime.id]
    }
  }

  protocol_configuration {
    server_protocol = "HTTP"
  }

  lifecycle_configuration {
    idle_runtime_session_timeout = 300 # end an idle session after 5 minutes
    max_lifetime                 = 3600
  }

  environment_variables = {
    DATABASE_URL           = "postgresql://${local.db_user}@${local.db_host}:5432/${local.platform.db_name}?sslmode=require"
    DB_PASSWORD_SECRET     = local.platform.db_secret_arn
    LITELLM_URL            = "http://litellm.${local.dns}:4000"
    LITELLM_API_KEY_SECRET = aws_secretsmanager_secret.agent_key.arn # the virtual key, not the master key
    DRAFT_MODEL            = "triage-draft"
    EMBED_MODEL            = "policy-embed"
    # No Langfuse on AWS, as for the worker.
    LANGFUSE_TRACING_ENABLED = "false"
    PYTHONUNBUFFERED         = "1"
    # Changes the runtime when a new image is pushed with the same tag, so AgentCore pulls it.
    IMAGE_DIGEST = data.aws_ecr_image.runtime.image_digest
  }

  depends_on = [aws_iam_role_policy.runtime]
}

data "aws_ecr_image" "runtime" {
  repository_name = aws_ecr_repository.app["aml-triage-agent-runtime"].name
  image_tag       = var.runtime_image_tag
}

# The worker's task role: invoke this runtime, nothing else.
resource "aws_iam_role" "worker" {
  name = "aml-triage-worker"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "worker_invoke_runtime" {
  role = aws_iam_role.worker.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = "bedrock-agentcore:InvokeAgentRuntime"
      Resource = [
        aws_bedrockagentcore_agent_runtime.graph.agent_runtime_arn,
        "${aws_bedrockagentcore_agent_runtime.graph.agent_runtime_arn}/runtime-endpoint/DEFAULT",
      ]
    }]
  })
}
