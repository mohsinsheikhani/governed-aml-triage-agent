data "aws_organizations_organization" "this" {}

locals {
  root_id = data.aws_organizations_organization.this.roots[0].id
}

# OU for the accounts where the triage agent runs.
resource "aws_organizations_organizational_unit" "aml_triage" {
  name      = "aml-triage"
  parent_id = local.root_id
}

# Member account. SCPs do not apply to the management account,
# so the agent's workloads and Bedrock calls run here.
resource "aws_organizations_account" "aml_triage" {
  name              = "aml-triage"
  email             = var.account_email
  parent_id         = aws_organizations_organizational_unit.aml_triage.id
  role_name         = "OrganizationAccountAccessRole"
  close_on_deletion = true

  lifecycle {
    # AWS does not return role_name after creation.
    ignore_changes = [role_name]
  }
}

# Denies Bedrock global cross-region inference profiles (global.*), which can
# run a model call in any region in the world.
resource "aws_organizations_policy" "deny_global_inference" {
  name        = "deny-bedrock-global-inference"
  description = "Deny Bedrock global cross-region inference profiles"
  type        = "SERVICE_CONTROL_POLICY"
  content     = file("${path.module}/policies/deny-bedrock-global-inference.json")
}

resource "aws_organizations_policy_attachment" "aml_triage" {
  policy_id = aws_organizations_policy.deny_global_inference.id
  target_id = aws_organizations_organizational_unit.aml_triage.id
}
