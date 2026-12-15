"""Runs the triage workflow and its activities. Run from agent/: uv run --env-file ../.env python -m src.worker

Needs the Temporal server. The API only starts workflows; this does the work.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor

from temporalio.client import Client
from temporalio.worker import Worker

from src.config import Settings
from src.workflows.activities import ALL
from src.workflows.triage import TriageWorkflow


async def main():
    client = await Client.connect(Settings.TEMPORAL_ADDRESS, namespace=Settings.TEMPORAL_NAMESPACE)
    with ThreadPoolExecutor(max_workers=Settings.ACTIVITY_THREADS) as pool:
        worker = Worker(client, task_queue=Settings.TEMPORAL_TASK_QUEUE, workflows=[TriageWorkflow],
                        activities=ALL, activity_executor=pool)
        print(f"worker on task queue {Settings.TEMPORAL_TASK_QUEUE!r} at {Settings.TEMPORAL_ADDRESS}, "
              f"namespace {Settings.TEMPORAL_NAMESPACE!r}", flush=True)
        await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
