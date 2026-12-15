"""The Langfuse client. Every span is masked (src/privacy/masking.py) before it leaves the process.

Reads LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY and LANGFUSE_BASE_URL from the environment.
Without them the agent runs untraced.
"""
from langfuse import Langfuse

from src.privacy.masking import mask_spans

langfuse = Langfuse(mask_otel_spans=mask_spans)
