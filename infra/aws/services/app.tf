# Our own services: the API (behind the load balancer, alb.tf) and the agent's Temporal worker.
# Images are built from the repo root and pushed to ECR (see the README). Same settings as
# the api and worker services in docker-compose.yml, with the AWS addresses.
#
# The API has no task role: it calls no AWS API. The worker's task role may only invoke the
# AgentCore runtime (agentcore.tf), which runs the draft graph. The worker itself makes no
# model call any more, so it gets neither LiteLLM key.

locals {
  app_images = {
    api    = "${aws_ecr_repository.app["aml-triage-api"].repository_url}:${var.api_image_tag}"
    worker = "${aws_ecr_repository.app["aml-triage-agent"].repository_url}:${var.agent_image_tag}"
  }

  # Shared by both. No password in the URL: libpq (psycopg) reads it from PGPASSWORD.
  app_env = {
    DATABASE_URL        = "postgresql://${local.db_user}@${local.db_host}:5432/${local.platform.db_name}?sslmode=require"
    TEMPORAL_ADDRESS    = "temporal.${local.dns}:7233"
    TEMPORAL_NAMESPACE  = "default"
    TEMPORAL_TASK_QUEUE = "triage"
    PYTHONUNBUFFERED    = "1"
  }

  app_services = {
    api = {
      cpu           = 256, memory = 512, task_role = null
      load_balancer = { port = 8000, grace_seconds = 60 }
      container = {
        image = local.app_images.api
        environment = merge(local.app_env, {
          OPENFGA_API_URL                = "http://openfga.${local.dns}:8080"
          CLOSE_APPROVAL_TIMEOUT_SECONDS = "86400"
        })
        secrets      = { PGPASSWORD = local.db_password_secret }
        portMappings = [8000]
        healthCheck = {
          command     = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/openapi.json')"]
          startPeriod = 30
        }
      }
    }

    worker = {
      cpu = 512, memory = 1024, task_role = aws_iam_role.worker.arn
      container = {
        image = local.app_images.worker
        environment = merge(local.app_env, {
          # The draft step runs in AgentCore Runtime. Without this the worker runs the graph itself.
          AGENT_RUNTIME_ARN = aws_bedrockagentcore_agent_runtime.graph.agent_runtime_arn
          AWS_REGION        = local.region
          ACTIVITY_THREADS  = "4"
          # No Langfuse on AWS: without keys the agent runs untraced. This also stops the
          # client from trying to export spans.
          LANGFUSE_TRACING_ENABLED = "false"
        })
        secrets = {
          PGPASSWORD = local.db_password_secret # the tools write case notes and decisions
        }
      }
    }
  }
}
