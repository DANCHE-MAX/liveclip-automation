"""Run the independent worker; no periodic source scanning."""
import asyncio
import logging
from datetime import timedelta
from temporalio.client import Client
from temporalio.worker import Worker
from .contracts import QUEUE
from .activities import execute_activity
from .workflow import ClipPilotV1


async def main():
    logging.basicConfig(level=logging.INFO)
    client=await Client.connect('127.0.0.1:7233',namespace='liveclip-pilot')
    async with Worker(client,task_queue=QUEUE,workflows=[ClipPilotV1],activities=[execute_activity],
                      max_concurrent_activities=2,graceful_shutdown_timeout=timedelta(seconds=10)):
        await asyncio.Event().wait()

if __name__=='__main__':asyncio.run(main())
