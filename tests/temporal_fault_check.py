"""Run real process-kill recovery matrix; all provider responses are synthetic."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
import uuid
from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.worker import Replayer
from liveclip.temporal_pilot.workflow import ClipPilotV1
from liveclip.doubao_audio import atomic_json
from tests.fault_fixture import make_media,make_job,Gateway,Fault

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'outputs/temporal_fault_recovery_build'
BLOCKED={'request_unknown','draft_unverified','published_unregistered'}
CASES=['none','automatic_retry','admit_receipt_lost','request_unknown','asr_response_saved','selection_response_saved','semantic_saved',
       'review_response_saved','review_saved','draft_unverified','draft_verified','published_unregistered','quota_committed','register_receipt_lost']


def new_run_directory():
    base=ROOT/'.test-artifacts/temporal_fault_recovery'/uuid.uuid4().hex
    base.mkdir(parents=True);return base


def assert_expected_blockage(case,state):
    expected={'request_unknown':('semantic','Paid request requires reconciliation'),
              'draft_unverified':('export','Uncertain publication/render'),
              'published_unregistered':('export','Unknown publication date/outcome')}
    step,reason=expected[case]
    assert state.get('status')=='needs_reconciliation' and state.get('step')==step and reason in state.get('reason',''),state


def assert_lock_released(root):
    from liveclip.workflow_locks import hold_resources
    with hold_resources(root,['clipping'],'fault-test-lock-probe') as receipt:return receipt


def effects(root):
    requests=Gateway(root,Fault(root,'none')).counts();renders=0;attempts={}
    path=root/'effects.sqlite3'
    if path.exists():
        with sqlite3.connect(path) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='renders'").fetchone():renders=db.execute('SELECT count(*) FROM renders').fetchone()[0]
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='effect_attempts'").fetchone():attempts=dict(db.execute('SELECT kind,count(*) FROM effect_attempts GROUP BY kind'))
    quota=root/'data/daily_clip_exports.sqlite3';counted=reserved=0
    if quota.exists():
        with sqlite3.connect(quota) as db:
            counted=db.execute('SELECT count(*) FROM clips').fetchone()[0]
            reserved=db.execute('SELECT coalesce(sum(count),0) FROM reservations').fetchone()[0]
    clips=list((root/'data/temporal_pilot/jobs').glob('*/clips/*.mp4'))
    return {'requests':requests,'renders':renders,'publish_attempts':attempts.get('publish',0),'quota_complete_attempts':attempts.get('quota_complete',0),'counted_clips':counted,'reserved_slots':reserved,'files':[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in clips]}

async def drive(client,base,queue,case,handles,progress):
    root=base/case;job=json.loads((root/'job.json').read_text());expected_fault=json.loads((root/'case.json').read_text())['fault'];started=time.monotonic();key='fault-'+base.name+'-'+case
    handle=await client.start_workflow('ClipPilotV1',{'job':job},id=key,task_queue=queue,id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE);handles.append(handle)
    try:
        if case=='admit_receipt_lost':
            try:await client.start_workflow('ClipPilotV1',{'job':job},id=key,task_queue=queue,id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE)
            except WorkflowAlreadyStartedError:pass
            else:raise AssertionError('Duplicate workflow accepted')
        signaled=set();state={};deadline=time.monotonic()+420
        while time.monotonic()<deadline:
            try:state=await handle.query('status')
            except Exception:await asyncio.sleep(.5);continue
            status=state.get('status')
            if status=='complete':break
            if status=='needs_reconciliation':
                if case not in BLOCKED:raise AssertionError('Unexpected blockage: '+json.dumps(state,ensure_ascii=False))
                break
            if status=='waiting_resource' and case!='automatic_retry':
                marker=(state.get('step'),len(list((root/'activity_receipts').glob('*.log'))))
                if marker not in signaled:await handle.signal('recheck');signaled.add(marker)
            await asyncio.sleep(.5)
        else:raise AssertionError('Deadline: '+json.dumps(state))
        hit=json.loads((root/'fault_hit.json').read_text()) if (root/'fault_hit.json').exists() else None
        if expected_fault!='none':assert hit and hit['point']==expected_fault,'Fault did not fire'
        if case=='automatic_retry':assert time.monotonic()-started>=55 and not signaled,'Automatic retry timer was bypassed'
        if case in BLOCKED:
            assert_expected_blockage(case,state)
            assert (await handle.describe()).status.name=='RUNNING'
            lock_probe=assert_lock_released(root)
            before=effects(root);receipts=len(list((root/'activity_receipts').glob('*.json')))
            await handle.signal('recheck')
            for _ in range(120):
                await asyncio.sleep(.5)
                again=await handle.query('status')
                if len(list((root/'activity_receipts').glob('*.json')))>receipts and again.get('status')=='needs_reconciliation':break
            else:raise AssertionError('Recheck did not settle')
            assert_expected_blockage(case,again)
            assert_lock_released(root)
            assert before==effects(root),'Blocked task repeated side effects'
            expected={'asr':1} if case=='request_unknown' else {'asr':1,'select':1,'review':1}
            assert before['requests']==expected,before
            assert before['renders']==(0 if case=='request_unknown' else 1),before
            assert before['counted_clips']==0,before
            assert len(before['files'])==(1 if case=='published_unregistered' else 0),before
            assert before['reserved_slots']==(0 if case=='request_unknown' else 1),before
            assert before['publish_attempts']==(1 if case=='published_unregistered' else 0),before
            assert before['quota_complete_attempts']==0,before
        else:
            result=await asyncio.wait_for(handle.result(),30);assert result['status']=='complete'
            observed=effects(root)
            assert observed['requests']=={'asr':1,'select':1,'review':1},observed
            assert observed['renders']==1 and observed['counted_clips']==1 and observed['reserved_slots']==1 and len(observed['files'])==1,observed
            assert observed['publish_attempts']==1 and observed['quota_complete_attempts']==1,observed
            final=json.loads((Path(job['output'])/'result.json').read_text())
            assert final['status']=='complete' and final['clips'][0]['sha256']==observed['files'][0]['sha256']
        history=await handle.fetch_history();(root/'history.json').write_text(history.to_json())
        if case=='automatic_retry':assert 'EVENT_TYPE_TIMER_FIRED' in history.to_json(),'No persisted timer firing'
        await Replayer(workflows=[ClipPilotV1]).replay_workflow(history)
        evidence={'case':case,'status':'passed','business_status':state['status'],'fault_hit':hit,'effects':effects(root),'history_replay':'passed','workflow_id':key,'synthetic_model':True,'elapsed_seconds':time.monotonic()-started,'recheck_signals_for_retry':len(signaled)}
        if case in BLOCKED:evidence.update(blockage_before=state,blockage_after_recheck=again,shared_lock_probe=lock_probe)
    except Exception as exc:
        evidence={'case':case,'status':'failed','error':type(exc).__name__+': '+str(exc),'effects':effects(root),'workflow_id':key}
    atomic_json(root/'evidence.json',evidence);progress[case]=evidence
    atomic_json(base/'progress.json',{k:{'status':v['status'],'business_status':v.get('business_status'),'error':v.get('error')} for k,v in progress.items()})
    print(json.dumps({'case':case,'status':evidence['status'],'error':evidence.get('error')},ensure_ascii=False),flush=True)
    return evidence

async def main():
    OUT.mkdir(exist_ok=True);base=new_run_directory()
    atomic_json(OUT/'latest.json',{'directory':str(base)})
    media=base/'synthetic_source.mp4';make_media(media)
    for case in CASES+['after_blocked']:
        make_job(base/case,media);atomic_json(base/case/'case.json',{'fault':'admit_receipt_lost' if case=='automatic_retry' else case if case!='after_blocked' else 'none'})
    queue='fault-tests-'+base.name;log=(base/'worker.log').open('ab');handles=[];progress={}
    client=await Client.connect('127.0.0.1:7233',namespace='liveclip-pilot')
    worker=subprocess.Popen([sys.executable,'-m','tests.temporal_fault_worker',str(base),queue],cwd=ROOT,stdout=log,stderr=log,start_new_session=True)
    try:
        for _ in range(100):
            if (base/'worker_ready.json').exists():break
            if worker.poll() is not None:raise RuntimeError('Worker exited')
            await asyncio.sleep(.2)
        else:raise RuntimeError('Worker did not start')
        # Establish the full real-media baseline before injecting failures.
        baseline=await drive(client,base,queue,'none',handles,progress)
        if baseline['status']!='passed':raise RuntimeError('Baseline failed; no fault results can be trusted')
        results=[baseline]
        results.extend(await asyncio.gather(*(drive(client,base,queue,c,handles,progress) for c in CASES if c!='none')))
        # Blocked workflows remain open while a later healthy job completes.
        isolation=await drive(client,base,queue,'after_blocked',handles,progress);results.append(isolation)
        blocked_open=[]
        for h in handles:
            if any(h.id.endswith('-'+c) for c in BLOCKED):blocked_open.append((await h.describe()).status.name=='RUNNING')
        assert len(blocked_open)==3 and all(blocked_open),'Blocked workflows unexpectedly closed'
        summary={'status':'passed' if all(r['status']=='passed' for r in results) else 'failed','cases':len(results),'passed':sum(r['status']=='passed' for r in results),'real_paid_calls':0,'synthetic_media':True,'synthetic_model':True,'blocked_isolation':isolation['status']=='passed','results':results}
        atomic_json(base/'result.json',summary)
        print(json.dumps({'status':summary['status'],'passed':summary['passed'],'cases':len(results),'directory':str(base)}),flush=True)
        if summary['status']!='passed':raise AssertionError('Fault matrix contains failed cases')
    except Exception as exc:
        atomic_json(base/'fatal.json',{'error_type':type(exc).__name__,'error':str(exc)})
        raise
    finally:
        cleanup=[]
        for h in handles:
            try:
                if (await h.describe()).status.name=='RUNNING':
                    await h.cancel()
                    try:await asyncio.wait_for(h.result(),10)
                    except Exception:pass
                cleanup.append({'workflow_id':h.id,'status':(await h.describe()).status.name})
            except Exception as exc:cleanup.append({'workflow_id':h.id,'error_type':type(exc).__name__})
        if worker.poll() is None:os.killpg(worker.pid,signal.SIGTERM);worker.wait(timeout=10)
        log.close()
        atomic_json(base/'cleanup.json',{'workflows':cleanup,'worker_exit':worker.returncode})
        if any(x.get('status') not in ('COMPLETED','CANCELED','FAILED','TERMINATED','TIMED_OUT') for x in cleanup):raise RuntimeError('Test workflow cleanup incomplete')

if __name__=='__main__':asyncio.run(main())
