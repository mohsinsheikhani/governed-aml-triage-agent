import os

from dotenv import load_dotenv

load_dotenv()   # does not override: real environment variables win


class Settings:
    # Where data/ and infra/local/openfga/ are. In the container both are mounted under /repo.
    REPO_DIR = os.getenv("REPO_DIR", "/repo")
    DATABASE_URL = os.getenv("DATABASE_URL")
    LITELLM_URL = os.getenv("LITELLM_URL", "http://127.0.0.1:4000")
    # The agent's virtual key, chosen by the user in .env. Init registers this exact value in LiteLLM.
    LITELLM_API_KEY = os.getenv("LITELLM_API_KEY")
    # Admin key, from infra/local/litellm/.env. Needed to create the agent's key.
    LITELLM_MASTER_KEY = os.getenv("LITELLM_MASTER_KEY")
    OPENFGA_API_URL = os.getenv("OPENFGA_API_URL", "http://127.0.0.1:8080")
    OPENFGA_STORE_NAME = os.getenv("OPENFGA_STORE_NAME", "sadafa-bank")
    TEMPORAL_ADDRESS = os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    TEMPORAL_NAMESPACE = os.getenv("TEMPORAL_NAMESPACE", "default")
    # How long Temporal keeps a finished workflow's history, in days
    TEMPORAL_RETENTION_DAYS = int(os.getenv("TEMPORAL_RETENTION_DAYS", 3))
    # How long to wait for LiteLLM, OpenFGA and Temporal to answer, in seconds
    WAIT_SECONDS = int(os.getenv("WAIT_SECONDS", 180))
