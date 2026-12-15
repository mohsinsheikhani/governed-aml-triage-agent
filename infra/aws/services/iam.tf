# Execution role: what ECS itself needs to start a task (pull images, write logs,
# put the secrets into environment variables). Shared by every task here; each task
# definition still asks only for the secrets it uses.
resource "aws_iam_role" "execution" {
  name = "aml-triage-ecs-execution"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "execution_secrets" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = "secretsmanager:GetSecretValue"
        Resource = [
          local.platform.db_secret_arn,
          aws_secretsmanager_secret.litellm_master_key.arn,
          aws_secretsmanager_secret.agent_key.arn,
        ]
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

# Task role for LiteLLM: the only task that may call Bedrock, and only for the two models.
# The "eu." inference profile sends each call to one of the EU regions listed in it,
# so the role needs the profile and the Claude model in each of those regions.
# Global inference profiles are denied anyway by the organization's SCP.
locals {
  claude_profile_regions = ["eu-central-1", "eu-west-1", "eu-west-3", "eu-north-1", "eu-south-1", "eu-south-2"]
}

resource "aws_iam_role" "litellm" {
  name = "aml-triage-litellm"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "litellm_bedrock" {
  role = aws_iam_role.litellm.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
      Resource = concat(
        ["arn:aws:bedrock:${local.region}:${var.account_id}:inference-profile/eu.anthropic.claude-sonnet-4-6"],
        [for r in local.claude_profile_regions : "arn:aws:bedrock:${r}::foundation-model/anthropic.claude-sonnet-4-6"],
        ["arn:aws:bedrock:${local.region}::foundation-model/cohere.embed-multilingual-v3"],
      )
    }]
  })
}
