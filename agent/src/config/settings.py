import os

from dotenv import load_dotenv

load_dotenv()   # does not override: real environment variables (for example on ECS) win


class Settings:
    DATABASE_URL = os.getenv("DATABASE_URL")
    # Every model call goes through the LiteLLM gateway. The agent holds a virtual key, never a provider key.
    LITELLM_URL = os.getenv("LITELLM_URL", "http://127.0.0.1:4000")
    LITELLM_API_KEY = os.getenv("LITELLM_API_KEY")
    # Only the kill switch command needs the master key. The worker never loads it.
    LITELLM_MASTER_KEY = os.getenv("LITELLM_MASTER_KEY")
    # Names defined in the LiteLLM config. Which provider and model sit behind them is decided there.
    DRAFT_MODEL = os.getenv("DRAFT_MODEL", "triage-draft")
    EMBED_MODEL = os.getenv("EMBED_MODEL", "policy-embed")
    TEMPORAL_ADDRESS = os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    TEMPORAL_NAMESPACE = os.getenv("TEMPORAL_NAMESPACE", "default")
    TEMPORAL_TASK_QUEUE = os.getenv("TEMPORAL_TASK_QUEUE", "triage")
    ACTIVITY_THREADS = int(os.getenv("ACTIVITY_THREADS", 4))
    # AWS only. When set, the worker's draft step runs in Amazon Bedrock AgentCore Runtime (src/runtime.py)
    # instead of in-process. Empty locally: docker compose runs the graph inside the worker.
    AGENT_RUNTIME_ARN = os.getenv("AGENT_RUNTIME_ARN")
    AWS_REGION = os.getenv("AWS_REGION", "eu-central-1")
    # AgentCore Runtime only: Secrets Manager IDs the runtime reads the virtual key and the database password from.
    LITELLM_API_KEY_SECRET = os.getenv("LITELLM_API_KEY_SECRET")
    DB_PASSWORD_SECRET = os.getenv("DB_PASSWORD_SECRET")
