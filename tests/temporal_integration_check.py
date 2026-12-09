"""Real Temporal persistence/restart test with test-only business activities."""
import asyncio
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import sys
import uuid
from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.worker import Replayer
from liveclip.temporal_pilot.workflow import ClipPilotV1

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'outputs/temporal_pilot_build/integration'

async def query_wait(handle,status,seconds=35):
    for _ in range(seconds*2):
        try:
            value=await handle.query('status')
            if value['status']==status:return value
        except Exception:pass
        await asyncio.sleep(.5)
    raise AssertionError('Status not reached: '+status)

def service_pid(role):
    label=f'gui/{os.getuid()}/com.canotwait.liveclip.temporal-pilot.{role}'
    r=subprocess.run(['launchctl','print',label],check=True,capture_output=True,text=True)
    return int(re.search(r'\bpid = (\d+)',r.stdout)[1])

async def main():
    OUT.mkdir(parents=True,exist_ok=True)
    run=OUT/uuid.uuid4().hex;run.mkdir();queue='pilot-test-'+run.name
    log=(run/'worker.log').open('ab')
    def start():return subprocess.Popen([sys.executable,'-m','tests.temporal_fake_worker',str(run),queue],cwd=ROOT,stdout=log,stderr=log,start_new_session=True)
    p=start()
    try:
        client=await Client.connect('127.0.0.1:7233',namespace='liveclip-pilot')
        key='pilot-integration-'+run.name
        h=await client.start_workflow('ClipPilotV1',{'job':{'id':key}},id=key,task_queue=queue,id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE)
        blocked=await query_wait(h,'needs_reconciliation')
        assert (await h.describe()).status.name=='RUNNING'
        try:
            await client.start_workflow('ClipPilotV1',{'job':{'id':key}},id=key,task_queue=queue,id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE)
        except WorkflowAlreadyStartedError:pass
        else:raise AssertionError('Duplicate workflow accepted')
        os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=5)
        old={role:service_pid(role) for role in ('server','worker')}
        os.kill(old['server'],signal.SIGKILL);os.kill(old['worker'],signal.SIGKILL)
        for _ in range(80):
            await asyncio.sleep(.5)
            try:
                new={role:service_pid(role) for role in ('server','worker')}
                if all(new[x]!=old[x] for x in old) and await client.service_client.check_health():break
            except Exception:pass
        else:raise AssertionError('launchd/Temporal restart did not recover')
        p=start()
        recovered=await query_wait(h,'needs_reconciliation')
        (run/'allow').write_text('test fixture resume')
        await h.signal('recheck')
        result=await asyncio.wait_for(h.result(),timeout=35)
        assert result['status']=='complete'
        history=await h.fetch_history()
        (run/'history.json').write_text(history.to_json())
        await Replayer(workflows=[ClipPilotV1]).replay_workflow(history)
        with sqlite3.connect(run/'effects.sqlite3') as db:rows=db.execute('SELECT step,count(*) FROM effects GROUP BY step').fetchall()
        assert len(rows)==7 and all(n==1 for _,n in rows),rows
        evidence={'status':'passed','workflow_id':key,'fake_business_activities':True,'paid_model_calls':0,
                  'blocked_before_restart':blocked,'recovered':recovered,'result':result,
                  'old_pids':old,'new_pids':new,'effects':rows,'history_replay':'passed'}
        (run/'result.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2))
        (OUT/'latest.json').write_text(json.dumps({'result':str(run/'result.json')}))
        print(json.dumps(evidence,ensure_ascii=False))
    finally:
        if p.poll() is None:os.killpg(p.pid,signal.SIGTERM);p.wait(timeout=10)
        log.close()

if __name__=='__main__':asyncio.run(main())
