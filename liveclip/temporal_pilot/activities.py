"""Async heartbeat wrapper around a cancellable, single-stage process group."""
import asyncio
import json
import os
from pathlib import Path
import signal
import sys
import time
from temporalio import activity
from .contracts import parse_job, STEPS
from .gates import read

ROOT=Path(__file__).resolve().parents[2]


async def run_process(args, payload, log_path, heartbeat, timeout=1740):
    with Path(log_path).open('ab') as log:
        process=await asyncio.create_subprocess_exec(*args,stdin=asyncio.subprocess.PIPE,stdout=log,stderr=log,start_new_session=True)
        try:
            process.stdin.write(payload)
            await process.stdin.drain()
            process.stdin.close()
            started=time.monotonic()
            while process.returncode is None:
                heartbeat()
                if time.monotonic()-started>=timeout: raise TimeoutError('Stage execution deadline')
                try:await asyncio.wait_for(process.wait(),timeout=min(.5,timeout))
                except asyncio.TimeoutError:pass
            if process.returncode: raise RuntimeError('Stage subprocess failed: '+str(process.returncode))
        finally:
            # Kill the entire group even when its leader already exited.
            try:os.killpg(process.pid,signal.SIGTERM)
            except ProcessLookupError:pass
            try:await asyncio.wait_for(process.wait(),timeout=3)
            except asyncio.TimeoutError:pass
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            await process.wait()


@activity.defn(name='clip_pilot_step_v1')
async def execute_activity(envelope: dict) -> dict:
    job=envelope['job']; step=envelope['step']
    if job!=parse_job(job,ROOT) or step not in STEPS: raise ValueError('Invalid admitted task')
    attempt=activity.info().workflow_run_id+'-'+activity.info().activity_id.replace('/','_')+'-'+str(activity.info().attempt)
    directory=ROOT/'data/temporal_pilot/activity_receipts'/job['id']
    directory.mkdir(parents=True,exist_ok=True)
    result=directory/(attempt+'.json')
    # Every scheduled activity gets a distinct ID; old receipts cannot mask new failures.
    await run_process([sys.executable,'-m','liveclip.temporal_pilot.runner'],
                      json.dumps({**envelope,'result_path':str(result)}).encode(),
                      directory/(attempt+'.log'),lambda:activity.heartbeat({'step':step}))
    return read(result)
