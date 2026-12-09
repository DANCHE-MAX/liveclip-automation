"""Test-only isolated queue; production workflow and real guarded stage runner."""
import asyncio
import json
from pathlib import Path
import sys
from temporalio import activity
from temporalio.client import Client
from temporalio.worker import Worker
from liveclip.temporal_pilot.activities import run_process
from liveclip.temporal_pilot.workflow import ClipPilotV1
from liveclip.temporal_pilot.contracts import parse_job
from liveclip.doubao_audio import atomic_json

BASE=None

@activity.defn(name='clip_pilot_step_v1')
async def execute(envelope:dict)->dict:
    job=envelope['job'];root=Path(job['root']).resolve()
    if not root.is_relative_to(BASE) or job!=parse_job(job,root):raise ValueError('Only isolated test jobs allowed')
    config=json.loads((root/'case.json').read_text())
    info=activity.info();name=info.workflow_run_id+'-'+info.activity_id.replace('/','_')
    receipts=root/'activity_receipts';receipts.mkdir(exist_ok=True);result=receipts/(name+'.json')
    await run_process([sys.executable,'-m','tests.fault_child'],json.dumps({**envelope,'fault':config['fault'],'result_path':str(result)}).encode(),receipts/(name+'.log'),lambda:activity.heartbeat(envelope['step']),timeout=120)
    return json.loads(result.read_text())

async def main():
    global BASE
    BASE=Path(sys.argv[1]).resolve();client=await Client.connect('127.0.0.1:7233',namespace='liveclip-pilot')
    async with Worker(client,task_queue=sys.argv[2],workflows=[ClipPilotV1],activities=[execute],max_concurrent_activities=2):
        atomic_json(BASE/'worker_ready.json',{'queue':sys.argv[2]})
        await asyncio.Event().wait()

if __name__=='__main__':asyncio.run(main())
