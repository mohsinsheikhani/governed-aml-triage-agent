resource "aws_ecs_cluster" "main" {
  name = "aml-triage"

  setting {
    name  = "containerInsights"
    value = "disabled" # on costs extra metrics; the logs below are enough for now
  }
}

resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name       = aws_ecs_cluster.main.name
  capacity_providers = ["FARGATE"]

  default_capacity_provider_strategy {
    capacity_provider = "FARGATE"
    weight            = 1
  }
}

# Service discovery: a Cloud Map private DNS namespace. Each service registers an A
# record, so litellm.aml-triage.local resolves to the task's private IP from anywhere
# in the VPC. Chosen over ECS Service Connect because the one-shot tasks (aws ecs
# run-task) and the bastion must reach the services too, and Service Connect names
# only resolve inside services that run its proxy.
resource "aws_service_discovery_private_dns_namespace" "main" {
  name = "aml-triage.local"
  vpc  = local.platform.vpc_id
}

resource "aws_service_discovery_service" "svc" {
  for_each = local.services
  name     = each.key

  dns_config {
    namespace_id   = aws_service_discovery_private_dns_namespace.main.id
    routing_policy = "MULTIVALUE"
    dns_records {
      type = "A"
      ttl  = 10
    }
  }
}

resource "aws_cloudwatch_log_group" "task" {
  for_each          = toset(concat(keys(local.services), keys(local.oneshots)))
  name              = "/ecs/aml-triage/${each.key}"
  retention_in_days = var.log_retention_days
}
