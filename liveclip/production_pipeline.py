"""Explicit future handoff enrollment. Local admission only, never platform writes."""
import json,time,re
from pathlib import Path
from .clipping_sop import digest
from .doubao_audio import atomic_json
VERSION='production_pipeline_v1'

def policy(root,*,include_disabled=False):
 from .material_worker import ACCOUNT,PLAN
 p=Path(root)/'config/production_pipeline.json'
 if not p.exists():return None
 if p.is_symlink():raise ValueError('Production policy is a symlink')
 c=json.loads(p.read_text())
 if c.get('version')!=VERSION or not c.get('authorization') or (c.get('account'),c.get('plan'))!=(ACCOUNT,PLAN) or c.get('policy')!='candidate_content_v7' or not isinstance(c.get('activated_at'),(float,int)):raise ValueError('Invalid production scope/policy')
 return c if c.get('enabled') is True or include_disabled else None

def enrollment_path(root,sha):
 if not isinstance(sha,str) or not re.fullmatch('[a-f0-9]{64}',sha):raise ValueError('Invalid enrolled source')
 return Path(root)/'data/production_pipeline/sources'/(sha+'.json')

def reserve_handoff(root,value):
 """Durable opt-in BEFORE manifest creation; retry never adopts old manifests."""
 root=Path(root).resolve();cfg=policy(root)
 if not cfg:return None
 from .temporal_pilot.contracts import parse_job
 from .temporal_pilot.runner import validate_source
 job=parse_job(value,root)
 if job.get('processor')!='speech_sentence_pause_v2':return None
 validate_source(job)
 p=root/'data/production_pipeline/handoff_intents'/(job['source_sha256']+'.json')
 v={'manifest_value':value,'job':job,'activation':cfg['activated_at'],'authorization':cfg['authorization'],'policy':cfg['policy']}
 if p.exists():
  if read_json(p)!=v:raise ValueError('Production handoff intent changed')
 else:atomic_json(p,v)
 return p

def read_json(p):return json.loads(Path(p).read_text())

def enroll_handoff(root,manifest):
 """Only called on creation of a new verified handoff, never a historical scan."""
 root=Path(root).resolve();cfg=policy(root)
 if not cfg:return None
 from .temporal_pilot.contracts import parse_job
 from .temporal_pilot.runner import validate_source
 from .workflow_locks import check_control
 check_control(root);manifest=Path(manifest);job=parse_job(json.loads(manifest.read_text()),root)
 if manifest!=root/'data/temporal_pilot/inbox'/job['source_sha256']/'manifest.json' or job.get('processor')!='speech_sentence_pause_v2':raise ValueError('Production handoff differs')
 intent=root/'data/production_pipeline/handoff_intents'/(job['source_sha256']+'.json')
 if not intent.exists():return None
 if read_json(intent)!={'manifest_value':read_json(manifest),'job':job,'activation':cfg['activated_at'],'authorization':cfg['authorization'],'policy':cfg['policy']}:raise ValueError('Production handoff lacks exact intent')
 validate_source(job)
 target=enrollment_path(root,job['source_sha256'])
 identity={'version':VERSION,'job':job,'manifest':str(manifest),'manifest_sha256':digest(manifest),'sop':job['sop_state'],'source_sha256':job['source_sha256'],'policy':cfg['policy'],'activation':cfg['activated_at'],'authorization':cfg['authorization']}
 # Source SOP is append-only: pin the completed first six immutable steps.
 steps=json.loads(Path(job['sop_state']).read_text())['steps']
 import hashlib
 identity['source_steps_sha256']=hashlib.sha256(json.dumps(steps[:6],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
 if target.exists():
  old=json.loads(target.read_text())
  if {k:v for k,v in old.items() if k!='enrolled_at'}!=identity:raise ValueError('Production enrollment changed')
 else:atomic_json(target,identity|{'enrolled_at':time.time()})
 return target

def enrolled(root,job,*,include_disabled=False):
 cfg=policy(root,include_disabled=include_disabled)
 if not cfg:return False
 p=enrollment_path(root,job['source_sha256'])
 if not p.exists():return False
 if any(x.is_symlink() for x in (p,*p.parents)):raise ValueError('Symlink enrollment')
 v=json.loads(p.read_text());manifest=Path(v['manifest'])
 if v.get('version')!=VERSION or v.get('job')!=job or v.get('activation')!=cfg['activated_at'] or v.get('authorization')!=cfg['authorization'] or v.get('policy')!=cfg['policy'] or digest(manifest)!=v['manifest_sha256']:raise ValueError('Production enrollment identity changed')
 import hashlib
 steps=json.loads(Path(job['sop_state']).read_text())['steps']
 if hashlib.sha256(json.dumps(steps[:6],sort_keys=True,ensure_ascii=False).encode()).hexdigest()!=v['source_steps_sha256']:raise ValueError('Enrolled source SOP changed')
 return True

def authorize_candidate(root,job):
 """Called only after complete validate_publication; no history auto-admission."""
 if not enrolled(root,job):return False
 from .material_worker import config,admission_open
 import fcntl
 path=Path(root)/'config/material_worker.json'
 with path.with_suffix('.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX);cfg=config(root)
  if not admission_open(cfg):return False
  if job['source_sha256'] not in cfg.get('authorized_source_sha256',[]):
   cfg['authorized_source_sha256']=[*cfg.get('authorized_source_sha256',[]),job['source_sha256']];atomic_json(path,cfg)
 return True

def recover_platform_hold(root,queue,backend,*,now=None):
 """At most one read-only preflight per 10 min, only for enrolled production keys."""
 from .material_worker import config,job_admitted,PLAN
 from .workflow_locks import check_control
 import fcntl
 root=Path(root).resolve();now=time.time() if now is None else now;cfg=config(root);production=policy(root)
 if not production or cfg.get('enabled') or cfg.get('hold_reason')!='platform_40100_readback' or not cfg.get('production_only'):return {'status':'held'}
 keys=set(cfg.get('production_active_keys',[]));jobs=[j for j in queue.all() if j['key'] in keys and job_admitted(cfg,j) and j['status'] not in ('complete','tag_complete')]
 if not jobs:return {'status':'idle'}
 record=root/'data/production_pipeline/platform_recovery.json';old=read_json(record) if record.exists() else {}
 if now-old.get('attempted_at',0)<600:return {'status':'cooling'}
 if old.get('attempts',0)>=3:return {'status':'held','reason':'bounded_readonly_recovery_exhausted'}
 check_control(root);state={'attempted_at':now,'attempts':old.get('attempts',0)+1,'key':jobs[0]['key'],'status':'checking','read_only':True};atomic_json(record,state)
 try:
  plan=backend.readonly_preflight(jobs[0])
  if not isinstance(plan,dict) or str(plan.get('ad_id'))!=PLAN or not plan.get('request_id') or plan.get('opt_status')!='ENABLE' or plan.get('status') not in ('DELIVERY_OK','LIVE_ROOM_OFF') or plan.get('marketing_goal')!='LIVE_PROM_GOODS' or not isinstance(plan.get('ids'),list):raise ValueError('Fixed plan preflight incomplete')
  check_control(root);path=root/'config/material_worker.json'
  with path.with_suffix('.lock').open('a') as lock:
   fcntl.flock(lock,fcntl.LOCK_EX)
   if config(root)!=cfg or policy(root)!=production:raise ValueError('Execution control changed during preflight')
   atomic_json(record,state|{'status':'verified','plan':plan})
   cfg.update(enabled=True,hold_reason=None,hold_resolution_receipt=str(record),hold_resolved_at=now);atomic_json(path,cfg)
  return {'status':'verified'}
 except Exception as e:
  atomic_json(record,state|{'status':'held','error_type':type(e).__name__,'api_error':getattr(e,'api_error',None)})
  if type(e).__name__=='NeedsLogin':raise
  return {'status':'held'}

def hold_after_api_error(root,error):
 """A new 40100 parks execution, but never invalidates durable admissions."""
 from .material_worker import config,admission_open
 import fcntl
 if isinstance(error,dict) and error.get('status') in ('complete','tag_complete','upload_ready'):return
 detail=error.get('api_error') if isinstance(error,dict) else getattr(error,'api_error',None)
 upload=(error.get('upload_response') or {}) if isinstance(error,dict) else {}
 append=(error.get('append_response') or {}) if isinstance(error,dict) else {}
 if not (isinstance(detail,dict) and detail.get('code')==40100 or upload.get('code')==40100 and error.get('error')=='Upload rejected; inspect response' or append.get('code')==40100 and error.get('error')=='Append rejected; inspect response'):return
 path=Path(root)/'config/material_worker.json'
 with path.with_suffix('.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX);cfg=config(root)
  if not cfg.get('production_only') or not cfg.get('enabled'):return
  receipt=Path(root)/'data/production_pipeline/platform_hold.json';atomic_json(receipt,{'at':time.time(),'api_error':detail,'upload_code':upload.get('code')})
  cfg.update(enabled=False,hold_reason='platform_40100_readback',hold_receipt=str(receipt));atomic_json(path,cfg)
 # New incident starts a bounded read-only recovery budget, never a write retry.
 recovery=Path(root)/'data/production_pipeline/platform_recovery.json'
 atomic_json(recovery,{'attempted_at':time.time(),'attempts':0,'status':'cooling'})
