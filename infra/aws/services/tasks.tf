# One-shot tasks, started by hand with `aws ecs run-task` (commands in the README).
# Same jobs as the db-setup, openfga-migrate and init services in docker-compose.yml.

locals {
  oneshots = {
    # Create the litellm, openfga, temporal and temporal_visibility databases on RDS and
    # bring Temporal's schemas up to date. Runs the same script as the local db-setup.
    db-setup = {
      cpu = 256, memory = 512, task_role = null
      container = {
        image      = local.images.temporal_admin
        entryPoint = ["sh", "-c"]
        command    = [file("${path.module}/../../local/init/databases.sh")]
        environment = {
          SQL_HOST                          = local.db_host
          SQL_USER                          = local.db_user
          SQL_TLS                           = "true"
          SQL_TLS_DISABLE_HOST_VERIFICATION = "true"
        }
        secrets = { SQL_PASSWORD = local.db_password_secret }
      }
    }

    # Create or update OpenFGA's tables in the openfga database.
    openfga-migrate = {
      cpu = 256, memory = 512, task_role = null
      container = {
        image       = local.images.openfga
        command     = ["migrate"]
        environment = local.openfga_env
        secrets     = { OPENFGA_DATASTORE_PASSWORD = local.db_password_secret }
      }
    }

    # Our init image (infra/local/init): register the agent's key in LiteLLM, load the data
    # if missing, seed the OpenFGA store sadafa-bank, register the Temporal namespace.
    # Each step skips what is done, so it is safe to rerun.
    init = {
      cpu = 512, memory = 2048, task_role = null
      container = {
        image = local.images.init
        environment = {
          # No password in the URL: libpq (psycopg) reads it from PGPASSWORD.
          DATABASE_URL     = "postgresql://${local.db_user}@${local.db_host}:5432/${local.platform.db_name}?sslmode=require"
          LITELLM_URL      = "http://litellm.${local.dns}:4000"
          OPENFGA_API_URL  = "http://openfga.${local.dns}:8080"
          TEMPORAL_ADDRESS = "temporal.${local.dns}:7233"
          PYTHONUNBUFFERED = "1"
        }
        secrets = {
          PGPASSWORD         = local.db_password_secret
          LITELLM_API_KEY    = aws_secretsmanager_secret.agent_key.arn
          LITELLM_MASTER_KEY = aws_secretsmanager_secret.litellm_master_key.arn
        }
      }
    }
  }
}
