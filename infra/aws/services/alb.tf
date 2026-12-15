# The API's public entry: an Application Load Balancer in the platform's public subnets,
# plain HTTP on port 80, open only to var.allowed_cidr (your own IP). No domain, no HTTPS yet.
# It forwards to the API tasks on port 8000, in the private subnets.

resource "aws_security_group" "alb" {
  name        = "aml-triage-alb"
  description = "API load balancer: HTTP from one IP, out to the API tasks"
  vpc_id      = local.platform.vpc_id
}

resource "aws_vpc_security_group_ingress_rule" "alb_http" {
  security_group_id = aws_security_group.alb.id
  description       = "HTTP from the allowed IP only"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  cidr_ipv4         = var.allowed_cidr
}

resource "aws_vpc_security_group_egress_rule" "alb_to_api" {
  security_group_id            = aws_security_group.alb.id
  description                  = "To the API tasks"
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
  referenced_security_group_id = aws_security_group.tasks.id
}

resource "aws_vpc_security_group_ingress_rule" "tasks_from_alb" {
  security_group_id            = aws_security_group.tasks.id
  description                  = "Load balancer to the API"
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
  referenced_security_group_id = aws_security_group.alb.id
}

resource "aws_lb" "api" {
  name                       = "aml-triage-api"
  load_balancer_type         = "application"
  internal                   = false
  subnets                    = local.platform.public_subnet_ids
  security_groups            = [aws_security_group.alb.id]
  drop_invalid_header_fields = true
  # POST /alerts/{id}/triage holds the connection until the draft is ready (a minute or two).
  # The default 60 s would cut it off.
  idle_timeout = 300
}

resource "aws_lb_target_group" "api" {
  name                 = "aml-triage-api"
  port                 = 8000
  protocol             = "HTTP"
  target_type          = "ip" # Fargate tasks register by IP
  vpc_id               = local.platform.vpc_id
  deregistration_delay = 30

  # The API has no health route. /openapi.json answers without a database or OpenFGA call,
  # the same check docker-compose.yml uses.
  health_check {
    path                = "/openapi.json"
    matcher             = "200"
    interval            = 15
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.api.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}
