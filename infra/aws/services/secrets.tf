# LiteLLM's master key (admin) and the agent's virtual key. Terraform makes both, so
# their values sit in the local state file (ignored by git), never in outputs.
# The database password is not here: RDS keeps it in its own secret (../platform).

resource "random_password" "litellm_master_key" {
  length  = 48
  special = false
}

resource "random_password" "agent_key" {
  length  = 48
  special = false
}

resource "aws_secretsmanager_secret" "litellm_master_key" {
  name                    = "aml-triage/litellm-master-key"
  description             = "LiteLLM admin key. Read by litellm and init only."
  recovery_window_in_days = 0 # so destroy and apply again works at once
}

resource "aws_secretsmanager_secret_version" "litellm_master_key" {
  secret_id     = aws_secretsmanager_secret.litellm_master_key.id
  secret_string = "sk-${random_password.litellm_master_key.result}"
}

resource "aws_secretsmanager_secret" "agent_key" {
  name                    = "aml-triage/litellm-agent-key"
  description             = "The agent's LiteLLM virtual key (alias triage-agent). Init registers it in LiteLLM."
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret_version" "agent_key" {
  secret_id     = aws_secretsmanager_secret.agent_key.id
  secret_string = "sk-${random_password.agent_key.result}"
}

locals {
  # ECS reads one JSON key of a secret with "<arn>:<key>::".
  db_password_secret = "${local.platform.db_secret_arn}:password::"
}
