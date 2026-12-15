output "rds_endpoint" {
  description = "Database host, reachable only from inside the VPC."
  value       = aws_db_instance.main.address
}

output "bastion_instance_id" {
  value = aws_instance.bastion.id
}

output "archive_bucket" {
  value = aws_s3_bucket.archive.id
}

output "kms_key_arn" {
  value = aws_kms_key.decisions.arn
}

output "export_function" {
  value = aws_lambda_function.export.function_name
}

output "db_secret_arn" {
  description = "Secrets Manager secret with the master user's username and password, managed by RDS."
  value       = aws_db_instance.main.master_user_secret[0].secret_arn
}

output "port_forward_command" {
  description = "Forward localhost:15432 to the database through the bastion. Needs the Session Manager plugin and credentials for this account (see the README)."
  value       = "aws ssm start-session --target ${aws_instance.bastion.id} --document-name AWS-StartPortForwardingSessionToRemoteHost --parameters host=${aws_db_instance.main.address},portNumber=5432,localPortNumber=15432 --region eu-central-1"
}

output "db_password_command" {
  description = "Print the master password. Needs credentials for this account (see the README)."
  value       = "aws secretsmanager get-secret-value --secret-id '${aws_db_instance.main.master_user_secret[0].secret_arn}' --query SecretString --output text --region eu-central-1 | jq -r .password"
}

output "access_role_arn" {
  description = "Role in this account that the default profile assumes, for the commands above."
  value       = "arn:aws:iam::${var.account_id}:role/OrganizationAccountAccessRole"
}

# Read by ../services through terraform_remote_state.
output "vpc_id" {
  value = aws_vpc.main.id
}

output "private_subnet_ids" {
  value = aws_subnet.private[*].id
}

output "db_security_group_id" {
  value = aws_security_group.db.id
}

output "bastion_security_group_id" {
  value = aws_security_group.bastion.id
}

output "db_name" {
  value = aws_db_instance.main.db_name
}

output "db_username" {
  value = aws_db_instance.main.username
}

output "public_subnet_ids" {
  value = aws_subnet.public[*].id
}
