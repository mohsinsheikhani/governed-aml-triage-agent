# The long-running services, one task each, same image versions as docker-compose.yml.
# The API and the worker are in app.tf.
# Each registers <name>.aml-triage.local in Cloud Map (cluster.tf).

locals {
  db_host = local.platform.rds_endpoint
  db_user = local.platform.db_username
  dns     = aws_service_discovery_private_dns_namespace.main.name

  images = {
    temporal       = "temporalio/server:1.32.3"
    temporal_admin = "temporalio/admin-tools:1.32.3"
    openfga        = "openfga/openfga:v1.23.1"
    litellm        = "ghcr.io/berriai/litellm:v1.113.2"
    analyzer       = "mcr.microsoft.com/presidio-analyzer:2.2.361" # 2.2.362 hangs at start
    anonymizer     = "mcr.microsoft.com/presidio-anonymizer:2.2.361"
    init           = "${aws_ecr_repository.app["aml-triage-init"].repository_url}:${var.init_image_tag}"
  }

  # OpenFGA's datastore, shared by the service and the migrate task. The password is
  # passed on its own (OPENFGA_DATASTORE_PASSWORD), so it needs no URL encoding.
  # RDS Postgres 16 requires TLS (rds.force_ssl), hence sslmode=require everywhere.
  openfga_env = {
    OPENFGA_DATASTORE_ENGINE = "postgres"
    OPENFGA_DATASTORE_URI    = "postgres://${local.db_user}@${local.db_host}:5432/openfga?sslmode=require"
  }

  # Every long-running service: the shared ones below and the API and the worker (app.tf).
  services = merge(local.shared_services, local.app_services)

  # Each service: size, ports, task role, and its container definition (without the
  # parts every container shares, added below).
  shared_services = {
    temporal = {
      cpu = 512, memory = 1024, task_role = null
      container = {
        image = local.images.temporal
        # The server reads a dynamic config file; compose mounts an empty one. Write it here instead.
        entryPoint = ["sh", "-c"]
        command    = ["echo '{}' > /tmp/dynamicconfig.yaml && exec /etc/temporal/entrypoint.sh"]
        environment = {
          DB                       = "postgres12"
          DB_PORT                  = "5432"
          POSTGRES_SEEDS           = local.db_host
          POSTGRES_USER            = local.db_user
          SQL_TLS_ENABLED          = "true" # TLS without CA check (SQL_HOST_VERIFICATION defaults to false)
          DYNAMIC_CONFIG_FILE_PATH = "/tmp/dynamicconfig.yaml"
          # Fewer connections than the defaults (20 and 10 per pool): db.t4g.micro allows about 80.
          SQL_MAX_CONNS          = "10"
          SQL_MAX_IDLE_CONNS     = "10"
          SQL_VIS_MAX_CONNS      = "5"
          SQL_VIS_MAX_IDLE_CONNS = "5"
        }
        secrets      = { POSTGRES_PWD = local.db_password_secret }
        portMappings = [7233, 7243]
        healthCheck = {
          # The HTTP API listens on the task's IP, not on 127.0.0.1.
          command     = ["CMD-SHELL", "wget -q -O /dev/null http://$(getent hosts $(hostname) | awk '{print $1}'):7243/api/v1/cluster-info"]
          startPeriod = 120
        }
      }
    }

    openfga = {
      cpu = 256, memory = 512, task_role = null
      container = {
        image   = local.images.openfga
        command = ["run"]
        environment = merge(local.openfga_env, {
          OPENFGA_PLAYGROUND_ENABLED       = "false"
          OPENFGA_DATASTORE_MAX_OPEN_CONNS = "10"
        })
        secrets      = { OPENFGA_DATASTORE_PASSWORD = local.db_password_secret }
        portMappings = [8080, 8081]
        healthCheck = {
          command     = ["CMD", "/usr/local/bin/grpc_health_probe", "-addr=127.0.0.1:8081"]
          startPeriod = 30
        }
      }
    }

    litellm = {
      cpu = 512, memory = 2048, task_role = aws_iam_role.litellm.arn
      container = {
        image = local.images.litellm
        # No volumes on Fargate: the config and the recognizers come in as base64
        # environment variables, from the same files the local stack mounts.
        # The database URL is built here so the password can be URL-encoded (it may hold # or ?).
        entryPoint = ["sh", "-c"]
        command = [<<-EOT
          set -e
          echo "$LITELLM_CONFIG_B64" | base64 -d > /app/config.yaml
          echo "$PRESIDIO_RECOGNIZERS_B64" | base64 -d > /app/presidio-recognizers.json
          export LITELLM_DATABASE_URL="$(python -c 'import os, urllib.parse as u; print("postgresql://%s:%s@%s:5432/litellm?sslmode=require&connection_limit=5" % (os.environ["DB_USER"], u.quote(os.environ.pop("DB_PASSWORD"), safe=""), os.environ["DB_HOST"]))')"
          unset DB_PASSWORD
          exec /app/docker-entrypoint.sh --config /app/config.yaml --port 4000
        EOT
        ]
        environment = {
          LITELLM_CONFIG_B64           = filebase64("${path.module}/../../local/litellm/config.yaml")
          PRESIDIO_RECOGNIZERS_B64     = filebase64("${path.module}/../../local/litellm/presidio-recognizers.json")
          DB_HOST                      = local.db_host
          DB_USER                      = local.db_user
          PRESIDIO_ANALYZER_API_BASE   = "http://presidio-analyzer.${local.dns}:3000"
          PRESIDIO_ANONYMIZER_API_BASE = "http://presidio-anonymizer.${local.dns}:3000"
          # Bedrock credentials come from the task role; no AWS keys anywhere.
        }
        secrets = {
          DB_PASSWORD        = local.db_password_secret
          LITELLM_MASTER_KEY = aws_secretsmanager_secret.litellm_master_key.arn
        }
        portMappings = [4000]
        healthCheck = {
          command     = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4000/health/liveliness')"]
          startPeriod = 180
        }
      }
    }

    presidio-analyzer = {
      cpu = 512, memory = 2048, task_role = null # loads a large spaCy model
      container = {
        image        = local.images.analyzer
        environment  = {}
        secrets      = {}
        portMappings = [3000]
      }
    }

    presidio-anonymizer = {
      cpu = 256, memory = 512, task_role = null
      container = {
        image        = local.images.anonymizer
        environment  = {}
        secrets      = {}
        portMappings = [3000]
      }
    }
  }
}

# Turns the short form above into an ECS container definition.
locals {
  container_definitions = {
    for name, s in merge(local.services, local.oneshots) : name => merge(
      { for k, v in s.container : k => v if !contains(["environment", "secrets", "portMappings", "healthCheck"], k) },
      {
        name         = name
        essential    = true
        environment  = [for k, v in s.container.environment : { name = k, value = v }]
        secrets      = [for k, v in s.container.secrets : { name = k, valueFrom = v }]
        portMappings = [for p in try(s.container.portMappings, []) : { containerPort = p, protocol = "tcp" }]
        logConfiguration = {
          logDriver = "awslogs"
          options = {
            awslogs-group         = aws_cloudwatch_log_group.task[name].name
            awslogs-region        = local.region
            awslogs-stream-prefix = name
          }
        }
      },
      try(s.container.healthCheck, null) == null ? {} : {
        healthCheck = merge({ interval = 15, timeout = 5, retries = 5 }, s.container.healthCheck)
      },
    )
  }
}

resource "aws_ecs_task_definition" "task" {
  for_each = merge(local.services, local.oneshots)

  family                   = "aml-triage-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = each.value.cpu
  memory                   = each.value.memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = each.value.task_role
  container_definitions    = jsonencode([local.container_definitions[each.key]])

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
}

resource "aws_ecs_service" "svc" {
  for_each = local.services

  name            = each.key
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.task[each.key].arn
  desired_count   = var.service_count
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = local.platform.private_subnet_ids
    security_groups  = [aws_security_group.tasks.id]
    assign_public_ip = false
  }

  service_registries {
    registry_arn = aws_service_discovery_service.svc[each.key].arn
  }

  # Only the API sits behind the load balancer (alb.tf).
  dynamic "load_balancer" {
    for_each = try(each.value.load_balancer, null) == null ? [] : [each.value.load_balancer]
    content {
      target_group_arn = aws_lb_target_group.api.arn
      container_name   = each.key
      container_port   = load_balancer.value.port
    }
  }
  health_check_grace_period_seconds = try(each.value.load_balancer.grace_seconds, null)

  # One task each: stop the old task before starting the new one on a deploy.
  # Temporal in particular should not run two copies against one database by accident.
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100

  propagate_tags = "SERVICE"

  # ECS needs the target group attached to the load balancer before a service can use it.
  depends_on = [aws_lb_listener.http]
}
