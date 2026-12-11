"""Whitelist-only downstream queue. Does not start clipping or discover old reports."""
import fcntl,hashlib,json,os,sqlite3,time,uuid,functools
from pathlib import Path

ACCOUNT='1795124141125659'
PLAN='1797385644951627'

def using_media(operation):
 @functools.wraps(operation)
 def wrapped(q,*args,**kwargs):
  with (q.root/'media_use.lock').open('a') as lock:
   fcntl.flock(lock,fcntl.LOCK_SH)
   return operation(q,*args,**kwargs)
 return wrapped

def admission_open(cfg):
 from .material_unattended import admission_open as check
 return check(cfg)

def config(root):
 p=Path(root)/'config/material_worker.json'
 c=json.loads(p.read_text()) if p.exists() else {'enabled':False}
 if (c.get('enabled') or c.get('hold_reason')=='platform_40100_readback' or 'authorized_source_sha256' in c) and (c.get('account'),c.get('plan'))!=(ACCOUNT,PLAN):raise ValueError('Material worker scope changed')
 if 'isolated_keys' in c and (not isinstance(c['isolated_keys'],list) or not all(isinstance(k,str) for k in c['isolated_keys'])):raise ValueError('Invalid material isolation whitelist')
 if 'authorized_source_sha256' in c:
  allowed=c['authorized_source_sha256']
  if not isinstance(allowed,list) or not all(isinstance(s,str) and len(s)==64 and set(s)<=set('0123456789abcdef') for s in allowed) or not isinstance(c.get('active_keys'),list) or not all(isinstance(k,str) for k in c['active_keys']):raise ValueError('Source admission requires an explicit valid key whitelist')
 return c

class Queue:
 def __init__(self,root):
  self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
  self.db=self.root/'queue.sqlite3'
  with self.connect() as c:c.execute('CREATE TABLE IF NOT EXISTS jobs (key TEXT PRIMARY KEY, state TEXT NOT NULL, next_at REAL NOT NULL DEFAULT 0)')
 def connect(self):
  c=sqlite3.connect(self.db,timeout=30);c.execute('PRAGMA synchronous=FULL');return c
 def get(self,key):
  with self.connect() as c:r=c.execute('SELECT state FROM jobs WHERE key=?',(key,)).fetchone()
  return json.loads(r[0]) if r else None
 def all(self):
  with self.connect() as c:return [json.loads(r[0]) for r in c.execute('SELECT state FROM jobs ORDER BY rowid')]
 def update(self,key,**values):
  with self.connect() as c:
   c.execute('BEGIN IMMEDIATE');j=json.loads(c.execute('SELECT state FROM jobs WHERE key=?',(key,)).fetchone()[0]);j.update(values,updated_at=time.time());c.execute('UPDATE jobs SET state=?, next_at=? WHERE key=?',(json.dumps(j,ensure_ascii=False),j.get('next_at',0),key))
  return j
 def enqueue(self,path,sha,evidence):
  key=ACCOUNT+':'+PLAN+':'+sha
  if self.get(key):return key
  p=Path(path)
  if p.is_symlink() or not p.is_file():raise ValueError('Missing or symlink clip')
  content=p.read_bytes()
  if hashlib.sha256(content).hexdigest()!=sha:raise ValueError('Clip fingerprint changed')
  spool=self.root/'spool';spool.mkdir(exist_ok=True);dest=spool/(sha+'.mp4');temp=spool/(uuid.uuid4().hex+'.tmp')
  try:
   with temp.open('xb') as f:f.write(content);f.flush();os.fsync(f.fileno())
   try:os.link(temp,dest)
   except FileExistsError:
    if hashlib.sha256(dest.read_bytes()).hexdigest()!=sha:raise ValueError('Spool changed')
  finally:temp.unlink(missing_ok=True)
  j={'key':key,'account':ACCOUNT,'plan':PLAN,'sha256':sha,'md5':hashlib.md5(content).hexdigest(),'path':str(dest.resolve()),'evidence':str(evidence),'status':'pending','created_at':time.time(),'next_at':0}
  with self.connect() as c:c.execute('INSERT OR IGNORE INTO jobs(key,state) VALUES (?,?)',(key,json.dumps(j,ensure_ascii=False)))
  return key

def enqueue_report(root,report):
 cfg=config(root)
 if not admission_open(cfg):return []
 r=json.loads(Path(report).read_text());clips=r.get('accepted')
 if r.get('status')!='complete' or not isinstance(clips,list):raise ValueError('Review incomplete')
 from datetime import datetime
 clips=[c for c in clips if not cfg.get('activated_at') or (c.get('generated_at') and datetime.fromisoformat(c['generated_at']).timestamp()>=cfg['activated_at'])]
 for clip in clips:
  if (clip.get('final_verification') or {}).get('status')!='verified' or not clip.get('review_evidence'):raise ValueError('Export/review evidence missing')
 q=Queue(Path(root)/'data/material_worker')
 return [q.enqueue(c['final_path'],c['sha256'],str(Path(report).resolve())) for c in clips]

def enqueue_verified_exports(root,clips,evidence):
 """Only called by the producer after verify_result and phase-9 publication."""
 cfg=config(root)
 if not admission_open(cfg):return []
 isolated=set(cfg.get('isolated_keys',[]))
 clips=[c for c in clips if ACCOUNT+':'+PLAN+':'+c['sha256'] not in isolated and (not cfg.get('activated_at') or c.get('published_at',0)>=cfg['activated_at'])]
 if not clips:return []
 q=Queue(Path(root)/'data/material_worker')
 keys=[q.enqueue(c['path'],c['sha256'],evidence) for c in clips]
 admit_source_exports(root,evidence,keys)
 return keys

def admit_source_exports(root,evidence,keys):
 """Bind the exact authorized sources to future verified queue entries only."""
 if not keys:return
 from .doubao_audio import atomic_json
 from .temporal_pilot.contracts import identity,MODEL
 root=Path(root).resolve();path=root/'config/material_worker.json'
 with path.with_suffix('.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  cfg=config(root)
  if not admission_open(cfg):return
  keys=[k for k in keys if k not in cfg.get('isolated_keys',[])]
  if not keys:return
  allowed=cfg.get('authorized_source_sha256',[])
  if not isinstance(allowed,list) or not all(isinstance(s,str) and len(s)==64 and set(s)<=set('0123456789abcdef') for s in allowed):raise ValueError('Source authorization malformed')
  if not allowed:return
  evidence=Path(evidence);manifest=json.loads(evidence.read_text());sha=manifest['source_sha256']
  if sha not in allowed:return
  expected=root/'data/temporal_pilot/jobs'/identity(sha,MODEL)/'product_v1/delivery_manifest.json'
  if evidence!=expected or any(p.is_symlink() for p in (evidence,*evidence.parents)):raise ValueError('Noncanonical export evidence')
  accepted={ACCOUNT+':'+PLAN+':'+c['sha256'] for c in manifest['clips']}
  if not set(keys)<=accepted:raise ValueError('Queue keys differ from authorized source export')
  if not isinstance(cfg.get('active_keys'),list):return
  merged=list(dict.fromkeys(cfg['active_keys']+keys))
  if merged==cfg['active_keys']:return
  proof=root/'data/material_worker/source_admissions'/hashlib.sha256(evidence.read_bytes()).hexdigest()
  atomic_json(proof.with_suffix('.json'),{'source_sha256':sha,'manifest':str(evidence),'manifest_sha256':hashlib.sha256(evidence.read_bytes()).hexdigest(),'keys':keys,'previous_active_keys':cfg['active_keys'],'intent_at':time.time()})
  cfg['active_keys']=merged;atomic_json(path,cfg)

def reconcile_rejected(q,j,stage):
 """Called only after fresh preflight and official absence readback."""
 response=j.get(stage+'_response') or {}
 if not j.get(stage+'_intent') or response.get('code') not in (40100,40102) or not response.get('request_id'):return j
 history=[*j.get('rejected_attempts',[]),{'stage':stage,'intent':j[stage+'_intent'],'response':response,'reconciled_absent_at':time.time()}]
 return q.update(j['key'],**{stage+'_intent':None,stage+'_response':None,'rejected_attempts':history})

@using_media
def upload_stage(q,key,backend):
 j=q.get(key)
 try:
  if (j['account'],j['plan'])!=(ACCOUNT,PLAN):raise ValueError('Forbidden target')
  if hashlib.sha256(Path(j['path']).read_bytes()).hexdigest()!=j['sha256']:raise ValueError('Spool changed')
  backend.preflight(j)
  def save(**v):
   nonlocal j
   j=q.update(key,**v)
  found=backend.lookup(j)
  if not found:
   j=reconcile_rejected(q,j,'upload')
   if j.get('upload_intent'):raise RuntimeError('Upload uncertain; reconciliation only')
   save(status='uploading',upload_intent=time.time())
   response=backend.upload(j);save(upload_response=response)
   if response.get('code')!=0:raise RuntimeError('Upload rejected; inspect response')
   found=backend.lookup(j)
   if not found:raise RuntimeError('Upload readback pending')
  if not found.get('id') or not found.get('material_id') or found.get('signature')!=j['md5'] or not found.get('request_id'):raise ValueError('Upload identity unknown')
  if j.get('video_id') and j['video_id']!=found['id']:raise ValueError('Video identity changed')
  save(status='tagging',video_id=found['id'],material_id=str(found['material_id']),upload_readback=found)
  return q.update(key,status='upload_ready',error=None,next_at=0)
 except Exception as e:
  if type(e).__name__=='WriteNotSent':q.update(key,upload_intent=None,upload_response=None)
  return q.update(key,status='blocked',error=str(e) if isinstance(e,(RuntimeError,ValueError)) else type(e).__name__,api_error=getattr(e,'api_error',None),next_at=time.time()+600)

def upload_batch(q,keys,backend_factory,concurrency=2):
 """Bounded upload stage only; caller owns the worker singleton lock.
 HTTP requests still use the unchanged shared application gate.
 """
 from concurrent.futures import ThreadPoolExecutor
 limit=max(1,min(2,int(concurrency)));selected=[]
 for key in dict.fromkeys(keys):
  j=q.get(key)
  if not j or j['status'] in ('complete','tag_complete','upload_ready') or j.get('video_id') or j.get('next_at',0)>time.time():continue
  selected.append(key)
  if len(selected)>=limit:break
 with ThreadPoolExecutor(max_workers=limit,thread_name_prefix='material-upload') as pool:
  futures=[pool.submit(lambda k:upload_stage(q,k,backend_factory()),key) for key in selected]
  return [f.result() for f in futures]

@using_media
def process(q,key,backend):
 j=q.get(key)
 if j['status'] in ('complete','tag_complete'):return j
 def save(**v):
  nonlocal j
  j=q.update(key,**v)
 try:
  if (j['account'],j['plan'])!=(ACCOUNT,PLAN):raise ValueError('Forbidden target')
  if hashlib.sha256(Path(j['path']).read_bytes()).hexdigest()!=j['sha256']:raise ValueError('Spool changed')
  backend.preflight(j)
  found=backend.lookup(j)
  if not found:
   j=reconcile_rejected(q,j,'upload')
   if j.get('upload_intent'):raise RuntimeError('Upload uncertain; reconciliation only')
   save(status='uploading',upload_intent=time.time())
   response=backend.upload(j);save(upload_response=response)
   if response.get('code')!=0:raise RuntimeError('Upload rejected; inspect response')
   found=backend.lookup(j)
   if not found:raise RuntimeError('Upload readback pending')
  if not found.get('id') or not found.get('material_id') or found.get('signature')!=j['md5'] or not found.get('request_id'):raise ValueError('Upload identity unknown')
  if j.get('video_id') and j['video_id']!=found['id']:raise ValueError('Video identity changed')
  save(status='tagging',video_id=found['id'],material_id=str(found['material_id']),upload_readback=found)
  tagged=backend.tag(j)
  if tagged.get('status')!='confirmed':raise RuntimeError('Tag readback incomplete')
  if j.get('operation')=='upload_tag_only':
   save(tag_readback=tagged,status='tag_complete',verified_at=time.time(),error=None,api_error=None,next_at=0)
   return j
  save(tag_readback=tagged,status='checking_plan')
  current=backend.detail(j)
  if not current.get('request_id') or not isinstance(current.get('ids'),list):raise ValueError('Plan evidence missing')
  before=j.get('before_ids',current['ids'])
  if not set(before).issubset(current['ids']):raise RuntimeError('Previous plan materials changed; inspect')
  present=j['video_id'] in current['ids'] or backend.membership(j)
  if isinstance(present,dict):save(membership_readback=present)
  if not present:
   j=reconcile_rejected(q,j,'append')
   if j.get('append_intent'):raise RuntimeError('Append uncertain; reconciliation only')
   if not j.get('cover_id'):
    if j.get('cover_intent'):raise RuntimeError('Cover uncertain; manual reconciliation needed')
    save(cover_intent=time.time(),status='cover_upload')
    cover=backend.cover(j)
    if not cover:raise RuntimeError('Cover ID missing')
    save(cover_id=cover)
   latest=backend.detail(j)
   if not latest.get('request_id') or not set(before).issubset(latest['ids']):raise RuntimeError('Plan changed before append')
   if j['video_id'] not in latest['ids']:
    save(before_ids=latest['ids'],append_intent=time.time(),status='appending')
    response=backend.append(j);save(append_response=response)
    if response.get('code')!=0:raise RuntimeError('Append rejected; inspect response')
   current=backend.detail(j)
   if not set(j['before_ids']).issubset(current['ids']):raise RuntimeError('Original plan members missing')
   if j['video_id'] not in current['ids']:
    membership=backend.membership(j)
    if not membership:raise RuntimeError('Append readback pending')
    save(membership_readback=membership)
  save(status='complete',plan_readback=current,verified_at=time.time(),error=None,api_error=None,next_at=0)
 except Exception as e:
  if type(e).__name__=='WriteNotSent':
   stage={'uploading':'upload','cover_upload':'cover','appending':'append'}.get(j['status'])
   if stage:
    save(**{stage+'_intent':None,stage+'_response':None,'not_sent_attempts':[*j.get('not_sent_attempts',[]),{'stage':stage,'intent':j.get(stage+'_intent'),'at':time.time()}]})
  # No raw HTTP exception text, URLs, tokens or browser DOM stored here.
  detail=str(e) if isinstance(e,(RuntimeError,ValueError)) else type(e).__name__
  save(status='needs_login' if type(e).__name__=='NeedsLogin' else 'blocked',error=detail,error_type=type(e).__name__,api_error=getattr(e,'api_error',None),plan_state=getattr(e,'plan_state',None),next_at=time.time()+600)
 return j


def enqueue_candidate_export(root,job,clip):
 """Admit a real candidate SOP9 independently of ZIP/source completion.

Keeps the exact existing account, plan, source and key whitelists. No API/UI
work happens here; complete/unknown queue rows and old spools are never reset.
 """
 from .export_delivery import validate_publication
 from .doubao_audio import atomic_json
 from .clipping_sop import digest
 root=Path(root).resolve();cfg=config(root);key=ACCOUNT+':'+PLAN+':'+clip['sha256']
 if not admission_open(cfg):return {'status':'disabled','keys':[],'admitted':False}
 if key in cfg.get('isolated_keys',[]):raise ValueError('Candidate material key is explicitly isolated')
 validate_publication(root,job,clip)
 if job['source_sha256'] not in cfg.get('authorized_source_sha256',[]):
  from .production_pipeline import authorize_candidate
  if not authorize_candidate(root,job):raise ValueError('Candidate source not authorized for material worker')
  cfg=config(root)
 out=Path(job['output'])/'product_v1';record=out/f'export_{clip["id"]:02d}.json';evidence=out/'candidate_publication'/f'{clip["id"]:02d}'/'delivery_manifest.json'
 if cfg.get('activated_at') and record.stat().st_mtime<cfg['activated_at']:raise ValueError('Candidate export predates material activation')
 q=Queue(root/'data/material_worker');key=q.enqueue(clip['path'],clip['sha256'],str(evidence));path=root/'config/material_worker.json'
 with path.with_suffix('.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX);cfg=config(root)
  if not admission_open(cfg):return {'status':'queued_paused','keys':[key],'admitted':False}
  if job['source_sha256'] not in cfg.get('authorized_source_sha256',[]) or key in cfg.get('isolated_keys',[]):raise ValueError('Candidate source/key authorization changed before admission')
  if not isinstance(cfg.get('active_keys'),list):raise ValueError('Explicit material key whitelist required')
  identity={'source_sha256':job['source_sha256'],'job_id':job['id'],'candidate_id':clip['id'],'clip_sha256':clip['sha256'],'manifest':str(evidence),'manifest_sha256':digest(evidence),'export_record_sha256':digest(record),'keys':[key]}
  proof=root/'data/material_worker/source_admissions'/(digest(evidence)+'_candidate.json')
  if proof.exists():
   old=json.loads(proof.read_text())
   if any(old.get(k)!=v for k,v in identity.items()):raise ValueError('Candidate material admission identity changed')
  else:atomic_json(proof,{**identity,'previous_active_keys':cfg['active_keys'],'intent_at':time.time()})
  if key not in cfg['active_keys']:
   cfg['active_keys']=[*cfg['active_keys'],key];atomic_json(path,cfg)
  if cfg.get('production_only'):
   from .production_pipeline import enrolled
   if enrolled(root,job) and key not in cfg.get('production_active_keys',[]):
    cfg['production_active_keys']=[*cfg.get('production_active_keys',[]),key];atomic_json(path,cfg)
 return {'status':q.get(key)['status'],'keys':[key],'admitted':True,'evidence':str(proof)}


def job_admitted(cfg,job):
 """Explicit isolation wins over any older active/validation whitelist."""
 if job['key'] in cfg.get('isolated_keys',[]):return False
 from .material_unattended import enabled as unattended_enabled
 if cfg.get('production_only') and not unattended_enabled(cfg) and job['key'] not in cfg.get('production_active_keys',[]):return False
 allowed=cfg.get('active_keys');only=cfg.get('validation_only_key')
 return job['key'] in allowed if allowed is not None else not only or job['key']==only
