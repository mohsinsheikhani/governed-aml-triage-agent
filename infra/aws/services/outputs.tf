output "cluster" {
  value = aws_ecs_cluster.main.name
}

output "namespace" {
  description = "Private DNS namespace. Services answer at <name>.<namespace>, inside the VPC only."
  value       = aws_service_discovery_private_dns_namespace.main.name
}

output "ecr_repositories" {
  value = { for k, r in aws_ecr_repository.app : k => r.repository_url }
}

output "litellm_master_key_secret" {
  description = "Secrets Manager secret name. The value is never shown here."
  value       = aws_secretsmanager_secret.litellm_master_key.name
}

output "agent_key_secret" {
  value = aws_secretsmanager_secret.agent_key.name
}

# `aws ecs run-task` needs the private subnets and the tasks' security group (see the README).
output "run_task_network" {
  description = "Value for aws ecs run-task --network-configuration."
  value       = "awsvpcConfiguration={subnets=[${join(",", local.platform.private_subnet_ids)}],securityGroups=[${aws_security_group.tasks.id}],assignPublicIp=DISABLED}"
}

output "api_url" {
  description = "The API, through the load balancer. Reachable from allowed_cidr only."
  value       = "http://${aws_lb.api.dns_name}"
}

output "agent_runtime_arn" {
  description = "The draft graph on AgentCore Runtime. The worker invokes it."
  value       = aws_bedrockagentcore_agent_runtime.graph.agent_runtime_arn
}

output "agent_runtime_log_group" {
  description = "CloudWatch log group of the runtime's DEFAULT endpoint."
  value       = "/aws/bedrock-agentcore/runtimes/${aws_bedrockagentcore_agent_runtime.graph.agent_runtime_id}-DEFAULT"
}
