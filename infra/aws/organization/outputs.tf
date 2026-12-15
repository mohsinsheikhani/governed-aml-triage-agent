output "account_id" {
  description = "The member account. Put it in ../platform/terraform.tfvars as account_id."
  value       = aws_organizations_account.aml_triage.id
}

output "ou_id" {
  value = aws_organizations_organizational_unit.aml_triage.id
}

output "scp_id" {
  value = aws_organizations_policy.deny_global_inference.id
}

output "trail_arn" {
  value = aws_cloudtrail.org.arn
}

output "trail_bucket" {
  value = aws_s3_bucket.trail.id
}
