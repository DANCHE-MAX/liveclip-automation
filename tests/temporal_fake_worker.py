"""Test-only worker. Never imported by the production worker."""
import asyncio
import json
from pathlib import Path
import sqlite3
import sys
from temporalio import activity
from temporalio.client import Client
from temporalio.worker import Worker
from liveclip.temporal_pilot.workflow import ClipPilotV1

ROOT=Path(sys.argv[1]) if __name__=='__main__' else None

@activity.defn(name='clip_pilot_step_v1')
async def fake_step(envelope:dict)->dict:
    job=envelope['job'];step=envelope['step']
    with sqlite3.connect(ROOT/'effects.sqlite3') as db:
        db.execute('CREATE TABLE IF NOT EXISTS effects(task TEXT,step TEXT,PRIMARY KEY(task,step))')
        db.execute('INSERT OR IGNORE INTO effects VALUES(?,?)',(job['id'],step))
    if step=='semantic' and not (ROOT/'allow').exists():
        return {'status':'needs_reconciliation','reason':'test-only durable wait'}
    return {'status':'complete' if step=='register' else 'ok'}

async def main():
    client=await Client.connect('127.0.0.1:7233',namespace='liveclip-pilot')
    async with Worker(client,task_queue=sys.argv[2],workflows=[ClipPilotV1],activities=[fake_step]):
        await asyncio.Event().wait()

if __name__=='__main__':asyncio.run(main())
