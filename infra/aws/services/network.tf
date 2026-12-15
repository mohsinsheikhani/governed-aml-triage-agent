# One security group for every ECS task. Tasks talk to each other freely, reach RDS
# on 5432, and go out through the NAT gateway (images, Bedrock, AWS APIs).
# Nothing outside the VPC can reach them: no public IPs, no load balancer.

resource "aws_security_group" "tasks" {
  name        = "aml-triage-tasks"
  description = "ECS tasks: each other, RDS, and outbound through the NAT"
  vpc_id      = local.platform.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "tasks_from_tasks" {
  security_group_id            = aws_security_group.tasks.id
  description                  = "Task to task (LiteLLM, Presidio, OpenFGA, Temporal)"
  ip_protocol                  = "tcp"
  from_port                    = 0
  to_port                      = 65535
  referenced_security_group_id = aws_security_group.tasks.id
}

resource "aws_vpc_security_group_egress_rule" "tasks_out" {
  security_group_id = aws_security_group.tasks.id
  description       = "Everything out: RDS, other tasks, and the internet through the NAT"
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
}

# RDS lives in ../platform; this rule lets the tasks in.
resource "aws_vpc_security_group_ingress_rule" "db_from_tasks" {
  security_group_id            = local.platform.db_security_group_id
  description                  = "ECS tasks"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = aws_security_group.tasks.id
}

# The bastion may call the services' HTTP ports, for health checks over Session Manager.
locals {
  bastion_ports = {
    litellm  = 4000
    openfga  = 8080
    temporal = 7243 # Temporal's HTTP API
  }
}

resource "aws_vpc_security_group_ingress_rule" "tasks_from_bastion" {
  for_each                     = local.bastion_ports
  security_group_id            = aws_security_group.tasks.id
  description                  = "Bastion to ${each.key}"
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
  referenced_security_group_id = local.platform.bastion_security_group_id
}

resource "aws_vpc_security_group_egress_rule" "bastion_to_tasks" {
  for_each                     = local.bastion_ports
  security_group_id            = local.platform.bastion_security_group_id
  description                  = "To ${each.key} on ECS"
  ip_protocol                  = "tcp"
  from_port                    = each.value
  to_port                      = each.value
  referenced_security_group_id = aws_security_group.tasks.id
}
