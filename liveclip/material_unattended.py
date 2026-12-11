"""Durable scheduling for explicitly authorized material work; no new API writes."""
import fcntl,json,os,time
from contextlib import contextmanager
from pathlib import Path
from .doubao_audio import atomic_json
from .material_worker import ACCOUNT,PLAN,config,job_admitted
from .workflow_locks import check_control

MACHINE_HOLDS={'platform_40100_readback','requested_batch_reconciliation'}

def enabled(cfg):
 value=cfg.get('unattended') or {}
 return value.get('version')==1 and value.get('enabled') is True and bool(value.get('authorization'))

@contextmanager
def try_worker_lock(root):
 p=Path(root)/'data/material_worker/worker.lock';p.parent.mkdir(parents=True,exist_ok=True)
 with p.open('a') as lock:
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:yield False;return
  yield True

def activate(root):
 """Caller owns worker.lock. Never enables execution or overrides a user pause."""
 root=Path(root);request=root/'config/material_unattended_request.json'
 if not request.exists():return
 v=json.loads(request.read_text())
 if v.get('version')!=1 or (v.get('account'),v.get('plan'))!=(ACCOUNT,PLAN) or not v.get('id') or not v.get('authorization'):raise ValueError('Invalid unattended authorization')
 path=root/'config/material_worker.json'
 with path.with_suffix('.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX);cfg=config(root)
  if (cfg.get('unattended') or {}).get('request_id')==v['id']:return
  if not isinstance(cfg.get('active_keys'),list):raise ValueError('Explicit authorized keys required')
  receipt=root/'data/material_worker/unattended_activation.json'
  atomic_json(receipt,{'request':v,'activated_at':time.time(),'pid':os.getpid(),'before_enabled':cfg.get('enabled'),'before_hold':cfg.get('hold_reason'),'active_keys':cfg['active_keys'],'isolated_keys':cfg.get('isolated_keys',[])})
  cfg['unattended']={'version':1,'enabled':True,'request_id':v['id'],'authorization':v['authorization'],'receipt':str(receipt)}
  # The kernel lock, not a stale PID, proves the former owner has exited.
  cfg.pop('manual_resume_owner',None);atomic_json(path,cfg)

def select_job(cfg,q,*,now=None):
 now=time.time() if now is None else now
 rows=[j for j in q.all() if job_admitted(cfg,j) and j['status'] not in ('complete','tag_complete') and j.get('next_at',0)<=now]
 return min(rows,key=lambda j:(j.get('last_attempt_at',0),j.get('created_at',0))) if rows else None

def record_result(q,result,*,now=None):
 now=time.time() if now is None else now
 if result['status'] in ('complete','tag_complete'):
  return q.update(result['key'],retry_attempts=0,last_attempt_at=now,next_at=0,execution_owner='unattended_worker',execution_pid=os.getpid())
 attempts=result.get('retry_attempts',0)+1
 return q.update(result['key'],retry_attempts=attempts,last_attempt_at=now,next_at=now+min(3600,600*2**min(attempts-1,3)),execution_owner='unattended_worker',execution_pid=os.getpid())

def recover_hold(root,q,backend,*,now=None):
 root=Path(root);now=time.time() if now is None else now;cfg=config(root)
 if not enabled(cfg) or cfg.get('enabled') or cfg.get('hold_reason') not in MACHINE_HOLDS:return {'status':'held'}
 check_control(root)
 jobs=[j for j in q.all() if job_admitted(cfg,j) and j['status'] not in ('complete','tag_complete')]
 if not jobs:
  # Empty machine holds still need future admission; no platform request now.
  return {'status':'idle'}
 p=root/'data/material_worker/unattended_recovery.json';old=json.loads(p.read_text()) if p.exists() else {}
 if now<old.get('next_at',0):return old
 attempts=old.get('attempts',0)+1
 state={'status':'cooling','attempted_at':now,'attempts':attempts,'next_at':now+min(3600,600*2**min(attempts-1,3)),'read_only':True,'key':jobs[0]['key'],'pid':os.getpid()}
 atomic_json(p,state) # Crash consumes this attempt and its cooldown.
 try:
  plan=backend.readonly_preflight({'account':ACCOUNT,'plan':PLAN,'operation':None})
  if not isinstance(plan,dict) or str(plan.get('ad_id'))!=PLAN or not plan.get('request_id') or plan.get('opt_status')!='ENABLE' or plan.get('status') not in ('DELIVERY_OK','LIVE_ROOM_OFF') or plan.get('marketing_goal')!='LIVE_PROM_GOODS' or not isinstance(plan.get('ids'),list):raise ValueError('Fixed plan preflight incomplete')
  check_control(root);path=root/'config/material_worker.json'
  with path.with_suffix('.lock').open('a') as lock:
   fcntl.flock(lock,fcntl.LOCK_EX)
   if config(root)!=cfg:raise ValueError('Execution control changed during recovery')
   atomic_json(p,state|{'status':'recovered','plan':plan,'next_at':0,'attempts':0})
   cfg.update(enabled=True,hold_reason=None,hold_resolved_at=now,hold_resolution_receipt=str(p));atomic_json(path,cfg)
  return {'status':'recovered'}
 except Exception as e:
  state.update(error_type=type(e).__name__,error=str(e)[:200] if isinstance(e,(RuntimeError,ValueError)) else type(e).__name__)
  atomic_json(p,state)
  if type(e).__name__=='NeedsLogin':raise
  return state

def admission_open(cfg):
 return bool(cfg.get('enabled') or cfg.get('hold_reason')=='platform_40100_readback' or enabled(cfg) and cfg.get('hold_reason') in MACHINE_HOLDS)

def cycle(root,q,backend):
 """One lock-owned tick; no external calls when paused or the queue is empty."""
 from .export_fanout import recover_material_exports
 from .material_worker import process
 from .production_pipeline import hold_after_api_error
 root=Path(root);check_control(root);cfg=config(root)
 if not admission_open(cfg):return {'status':'paused'}
 recover_material_exports(root)
 if not cfg.get('enabled'):
  atomic_json(root/'data/material_worker/status.json',{'status':'recovering','pid':os.getpid(),'checked_at':time.time(),'execution_owner':'unattended_worker'})
  result=recover_hold(root,q,backend)
  if result['status']!='recovered':return result
 parallel_uploads(root,q,backend)
 cfg=config(root)
 if not cfg.get("enabled"):return {"status":"held"}
 job=select_job(cfg,q)
 if not job:
  pending=[j for j in q.all() if job_admitted(cfg,j) and j['status'] not in ('complete','tag_complete')]
  return {'status':'cooling' if pending else 'idle','next_at':min((j.get('next_at',0) for j in pending),default=None)}
 atomic_json(root/'data/material_worker/status.json',{'status':'processing','job':job['key'],'pid':os.getpid(),'checked_at':time.time(),'execution_owner':'unattended_worker'})
 result=process(q,job['key'],backend)
 if result.get('error_type') in ('TargetClosedError','Error'):
  try:backend.browser.close()
  except Exception:backend.browser.context=None
 hold_after_api_error(root,result);result=record_result(q,result)
 return {k:result.get(k) for k in ('status','key','error','next_at','retry_attempts','execution_owner')}

def parallel_uploads(root,q,backend):
 """Two upload-only threads; browser and plan writes stay on the coordinator."""
 from .material_worker import upload_batch
 from .production_pipeline import hold_after_api_error
 cfg=config(root)
 if not cfg.get('enabled') or int(cfg.get('upload_concurrency',1))<2:return []
 candidates=[j for j in q.all() if job_admitted(cfg,j) and j['status'] not in ('complete','tag_complete','upload_ready') and not j.get('video_id') and j.get('next_at',0)<=time.time()]
 candidates=sorted(candidates,key=lambda j:(j.get('last_attempt_at',0),j.get('created_at',0)))[:2]
 if not candidates:return []
 backend.preflight(candidates[0])
 atomic_json(Path(root)/'data/material_worker/status.json',{'status':'processing','stage':'parallel_upload','upload_concurrency':2,'jobs':[j['key'] for j in candidates],'pid':os.getpid(),'checked_at':time.time()})
 def factory():
  child=backend.upload_backend();child.preflight=child.upload_preflight;return child
 results=upload_batch(q,[j['key'] for j in candidates],factory,2)
 for result in results:
  hold_after_api_error(root,result)
  if result['status']=='blocked':record_result(q,result)
 return results
