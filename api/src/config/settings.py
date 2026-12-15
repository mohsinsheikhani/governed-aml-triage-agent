import os

from dotenv import load_dotenv

load_dotenv()   # does not override: real environment variables (for example on ECS) win


class Settings:
    DATABASE_URL = os.getenv("DATABASE_URL")
    TEMPORAL_ADDRESS = os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    TEMPORAL_NAMESPACE = os.getenv("TEMPORAL_NAMESPACE", "default")
    TEMPORAL_TASK_QUEUE = os.getenv("TEMPORAL_TASK_QUEUE", "triage")
    CLOSE_APPROVAL_TIMEOUT_SECONDS = int(os.getenv("CLOSE_APPROVAL_TIMEOUT_SECONDS", 24 * 3600))
    OPENFGA_API_URL = os.getenv("OPENFGA_API_URL", "http://127.0.0.1:8080")
    # Leave both IDs empty to use the newest store with this name and its latest model (see services/authz.py)
    OPENFGA_STORE_NAME = os.getenv("OPENFGA_STORE_NAME", "sadafa-bank")
    OPENFGA_STORE_ID = os.getenv("OPENFGA_STORE_ID")
    OPENFGA_MODEL_ID = os.getenv("OPENFGA_MODEL_ID")
