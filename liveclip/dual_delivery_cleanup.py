"""Source-level dual delivery barrier and exact local cleanup; no network calls.

Historical evidence is usable only for terminal status, never for new publication.
"""
import fcntl,json,re,time
from pathlib import Path
from .clipping_sop import digest
from .doubao_audio import atomic_json
from .material_worker import ACCOUNT,PLAN,Queue
from .production_pipeline import policy,enrolled,enrollment_path
from .workflow_locks import hold_resources,check_control
VERSION='dual_delivery_cleanup_v1'

def read(p):return json.loads(Path(p).read_text())
def req(v):return isinstance(v,dict) and isinstance(v.get('request_id'),str) and bool(v['request_id'])
def material_snapshot(j):
 fields=('key','status','account','plan','operation','sha256','md5','path','video_id','material_id','tag_readback','plan_readback','before_ids','membership_readback')
 v={k:j[k] for k in fields if k in j}
 v['upload_readback']={k:j['upload_readback'][k] for k in ('id','material_id','signature','request_id') if k in j['upload_readback']}
 return v
def verify_material(j):
 if not isinstance(j,dict) or j.get('status')!='complete' or (j.get('account'),j.get('plan'))!=(ACCOUNT,PLAN) or j.get('operation')=='upload_tag_only':raise ValueError('Full material completion required')
 if not re.fullmatch('[a-f0-9]{64}',j.get('sha256','')) or not re.fullmatch('[a-f0-9]{32}',j.get('md5','')) or not isinstance(j.get('video_id'),str) or not j['video_id'] or not re.fullmatch('[1-9][0-9]*',str(j.get('material_id',''))) or j.get('key')!=ACCOUNT+':'+PLAN+':'+j['sha256']:raise ValueError('Material identity malformed')
 u=j.get('upload_readback',{});t=j.get('tag_readback',{});tr=t.get('readback',{});p=j.get('plan_readback',{});m=j.get('membership_readback',{})
 if not req(u) or u.get('id')!=j['video_id'] or str(u.get('material_id'))!=str(j['material_id']) or u.get('signature')!=j['md5']:raise ValueError('Upload identity readback incomplete')
 tags=tr.get('tags');before=t.get('before_tags',[])
 if t.get('status')!='confirmed' or not req(tr) or not isinstance(tags,list) or any(not isinstance(x,str) for x in tags) or '切片' not in tags or not isinstance(before,list) or not set(before)<=set(tags):raise ValueError('Tag readback incomplete')
 if tr.get('video_id',tr.get('id'))!=j['video_id'] or str(tr.get('material_id'))!=str(j['material_id']) or tr.get('md5',tr.get('signature'))!=j['md5']:raise ValueError('Tag identity differs')
 ids=p.get('ids');old=j.get('before_ids',[])
 if not req(p) or str(p.get('ad_id'))!=PLAN or not isinstance(ids,list) or any(not isinstance(x,str) or not x for x in ids) or not isinstance(old,list) or not set(old)<=set(ids):raise ValueError('Plan or previous member readback incomplete')
 if j['video_id'] not in ids and not (req(m) and m.get('retained') is True and m.get('video_id')==j['video_id'] and str(m.get('material_id'))==str(j['material_id'])):raise ValueError('Plan membership unknown')
 return True

def folder(root,job):return Path(root)/'data/production_pipeline/cleanup'/job['source_sha256']
def safe(root,p):
 p=Path(p);root=Path(root).resolve()
 if not p.is_absolute() or not p.is_relative_to(root) or p.resolve()!=p or any(x.is_symlink() for x in (p,*p.parents)):raise ValueError('Unsafe cleanup path')
 return p

def guard_legacy_move(root,item):
 """Old stage/sweep may not release any future-pipeline asset, even incidentally."""
 root=Path(root).resolve()
 p=Path(item['path']);sha=item['sha256']
 for receipt in (root/'data/production_pipeline/sources').glob('*.json'):
  job=read(receipt)['job'];hashes={job['source_sha256']};paths={job['source']}
  for e in (Path(job['output'])/'product_v1').glob('export_[0-9][0-9].json'):
   c=read(e);hashes.add(c['sha256']);paths.update([c['path'],*c.get('cleanup_paths',[])])
  if sha in hashes or str(p) in paths or p.is_relative_to(Path(job.get('output',root/'nonexistent'))):raise ValueError('Dual-channel production asset cannot use legacy ZIP-only cleanup')
  # A ZIP itself has a different hash, but its recorded source shares this barrier.
  for pr in (root/'data/media_lifecycle/packages').glob('*.json'):
   v=read(pr)
   if v.get('archive')==str(p) and any(x.get('sha256') in hashes for x in v.get('items',[])):raise ValueError('Production ZIP requires both delivery channels')

def collect(root,job):
 """Freeze complete siblings and independent existing official/delivery receipts."""
 root=Path(root).resolve()
 if not enrolled(root,job):raise ValueError('Source is not enrolled in future production')
 from .temporal_pilot.store import Store
 from .acquisition_feedback import _clipping
 from .clip_progress import summarize
 from .export_delivery import source_receipts,index,validate_publication,verify_archive
 stored=Store(root).get(job['id'])
 if stored['job']!=job or stored['status']!='complete':raise ValueError('Source and siblings not terminal')
 member={'sha256':job['source_sha256'],'path':job['source'],'manifest':str(root/'data/temporal_pilot/inbox'/job['source_sha256']/'manifest.json')}
 _,hashes=_clipping(root,member)
 if not hashes:raise ValueError('Zero-output original retained')
 out=Path(job['output'])/'product_v1';clips=read(out/'delivery_manifest.json')['clips']
 if [c['sha256'] for c in clips]!=hashes:raise ValueError('Frozen source export set differs')
 zip_proofs=source_receipts(root,job,hashes);entries=index(root)['jobs'];q=Queue(root/'data/material_worker');jobs=[];files={};pins={};inventories=[]
 def pin(p):
  p=safe(root,p)
  if p.suffix!='.json' or not p.is_file():raise ValueError('Missing audit JSON')
  pins[str(p)]=digest(p)
 def add(p,sha,kind):
  p=safe(root,p)
  if p.suffix not in ('.zip','.mp4') or not p.is_file() or digest(p)!=sha:raise ValueError('Cleanup media fingerprint differs')
  row={'path':str(p),'sha256':sha,'bytes':p.stat().st_size,'kind':kind}
  if str(p) in files and files[str(p)]!=row:raise ValueError('Shared path has conflicting identity')
  files[str(p)]=row
 add(job['source'],job['source_sha256'],'original');pin(enrollment_path(root,job['source_sha256']));pin(job['sop_state']);pin(out/'delivery_manifest.json');pin(out/'selection.json');pin(out/'review_result.json')
 for clip in clips:
  validate_publication(root,job,clip)
  key=ACCOUNT+':'+PLAN+':'+clip['sha256'];j=q.get(key);verify_material(j);jobs.append(material_snapshot(j))
  add(clip['path'],clip['sha256'],'clip')
  for path in clip.get('cleanup_paths',[]):add(path,clip['sha256'],'clip')
  add(j['path'],clip['sha256'],'spool')
  pub=out/'candidate_publication'/f'{clip["id"]:02d}'
  from .temporal_pilot.candidate_exports import published_result_path
  for p in [out/f'export_{clip["id"]:02d}.json',pub/'binding.json',pub/'steps.json',pub/'delivery_manifest.json',published_result_path(job,out,clip['id'])]:pin(p)
  delivery=root/'data/export_delivery/jobs'/clip['sha256'];manifest=read(delivery/'package_manifest.json');pin(delivery/'package_manifest.json')
  for i,package in enumerate(manifest['packages'],1):
   inventory=verify_archive(package,job,clip);journal=delivery/f'cloud_{i:02d}'
   add(package['path'],package['sha256'],'zip');add(journal/'download_verified.zip',package['sha256'],'zip')
   inventories.append({'journal':str(journal),'archive':package['path'],'package_sha256':package['sha256'],'manifest':inventory})
   for name in ['delivery_identity.json','finish.json','download_verification.json','permission_readback.json','metadata.json','send_intent.json','send.json','message_readback.json']:pin(journal/name)
   pin(delivery/'delivery_result.json')
   provenance=root/'data/media_lifecycle/packages'/( __import__('hashlib').sha256(package['path'].encode()).hexdigest()+'.json')
   if provenance.exists():
    for item in read(provenance).get('items',[]):
     if item['sha256'] not in {job['source_sha256'],clip['sha256']}:raise ValueError('Unrelated package media')
     add(item['path'],item['sha256'],'original' if item['sha256']==job['source_sha256'] else 'clip')
 # No other pending ZIP may reference this source (including an alternate legacy owner).
 for entry in entries.values():
  if entry['job']['source_sha256']==job['source_sha256'] and entry['clip_sha256'] not in hashes:raise ValueError('Another source delivery owner remains')
 value={'version':VERSION,'authorization':policy(root)['authorization'],'job':job,'clips':hashes,'summary':summarize(job,stored['status']),'zip_proofs':zip_proofs,'material_jobs':jobs,'files':sorted(files.values(),key=lambda x:(x['kind']=='original',x['path'])),'pins':pins,'inventories':inventories,'created_at':time.time()}
 check_shared(root,value);return value

def check_shared(root,v):
 own={i['archive'] for i in v['inventories']};paths={x['path'] for x in v['files']};hashes={v['job']['source_sha256'],*v['clips']}
 for p in (Path(root)/'data/media_lifecycle/packages').glob('*.json'):
  entry=read(p)
  if entry.get('archive') in own:continue
  if entry.get('delivered') is not True and any(x.get('path') in paths or x.get('sha256') in hashes for x in entry.get('items',[])):raise ValueError('Media still referenced by another pending ZIP')

def validate_decision(root,job,v,*,history=False):
 cfg=policy(root,include_disabled=history)
 if not cfg or v.get('version')!=VERSION or v.get('job')!=job or not enrolled(root,job,include_disabled=history) or v.get('authorization')!=cfg['authorization']:raise ValueError('Cleanup decision scope differs')
 from .temporal_pilot.store import Store
 saved=Store(root).get(job['id'])
 if saved['job']!=job or saved['status']!='complete':raise ValueError('Cleanup source no longer terminal')
 for p,sha in v['pins'].items():
  if digest(safe(root,p))!=sha:raise ValueError('Pinned cleanup evidence changed')
 current=Queue(Path(root)/'data/material_worker');fields=('key','status','account','plan','sha256','md5','path','video_id','material_id','upload_readback','tag_readback','plan_readback','before_ids','membership_readback')
 for j in v['material_jobs']:
  verify_material(j);now=current.get(j['key'])
  if not now or material_snapshot(now)!=j:raise ValueError('Completed material receipt changed')
 if {j['sha256'] for j in v['material_jobs']}!=set(v['clips']) or not v['clips']:raise ValueError('Cleanup clip coverage incomplete')
 paths=set()
 allowed={job['source_sha256'],*v['clips'],*[i['package_sha256'] for i in v['inventories']]}
 for item in v['files']:
  p=safe(root,item['path'])
  if p.suffix not in ('.mp4','.zip') or str(p) in paths or item['sha256'] not in allowed or type(item['bytes']) is not int or item['bytes']<=0:raise ValueError('Invalid exact cleanup inventory')
  paths.add(str(p))
 check_shared(root,v);return v

def run_one(root,job,*,apply=False):
 root=Path(root).resolve();d=folder(root,job);decision=d/'decision.json';progress=d/'progress.json'
 from .media_lifecycle import locked
 with hold_resources(root,['clipping','delivery'],'dual_delivery_cleanup'),locked(root):
  media_lock=root/'data/material_worker/media_use.lock';media_lock.parent.mkdir(parents=True,exist_ok=True)
  with media_lock.open('a') as lock:
   fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
   v=validate_decision(root,job,read(decision)) if decision.exists() else collect(root,job)
   if not apply:return {'status':'eligible','source_sha256':job['source_sha256'],'files':len(v['files']),'bytes':sum(x['bytes'] for x in v['files'])}
   if not decision.exists():atomic_json(decision,v)
   if progress.exists():
    state=read(progress)
    if state.get('decision_sha256')!=digest(decision):raise ValueError('Cleanup progress decision changed')
   else:state={'decision_sha256':digest(decision),'status':'deleting','files':[{**x,'status':'pending'} for x in v['files']]}
   if [{k:x[k] for k in ('path','sha256','bytes','kind')} for x in state['files']]!=v['files']:raise ValueError('Cleanup progress inventory changed')
   # Validate ALL remaining bytes before deleting any of them; unknown absence blocks.
   for row in state['files']:
    p=safe(root,row['path'])
    if p.exists():
     if row['status']=='deleted' or p.stat().st_size!=row['bytes'] or digest(p)!=row['sha256']:raise ValueError('Cleanup bytes changed or reappeared')
    elif row['status'] not in ('delete_intent','deleted'):raise ValueError('Missing media without deletion intent')
   for inv in v['inventories']:
    target=Path(inv['journal'])/'retained_zip_inventory.json';retained={k:inv[k] for k in ('package_sha256','manifest')}
    if target.exists() and read(target)!=retained:raise ValueError('Retained ZIP inventory differs')
    atomic_json(target,retained)
   for row in state['files']:
    check_control(root);p=safe(root,row['path'])
    if not enrolled(root,job):raise ValueError('Production cleanup paused')
    if row['status']=='deleted':continue
    if p.exists():
     row.update(status='delete_intent',intent_at=time.time());atomic_json(progress,state)
     if p.stat().st_size!=row['bytes'] or digest(p)!=row['sha256']:raise ValueError('Media changed immediately before deletion')
     p.unlink()
    row.update(status='deleted',deleted_at=time.time());atomic_json(progress,state)
   state.update(status='complete',completed_at=time.time());atomic_json(progress,state)
   return {'status':'complete','source_sha256':job['source_sha256'],'files':len(state['files']),'bytes':sum(x['bytes'] for x in state['files'])}

def historical(root,job):
 """Only completed, immutable two-channel decisions can replace deleted status bytes."""
 d=folder(root,job);p=d/'progress.json'
 if not p.exists():return None
 state=read(p)
 if state.get('status')!='complete':return None
 decision=d/'decision.json'
 if state.get('decision_sha256')!=digest(decision):raise ValueError('Historical cleanup decision changed')
 v=validate_decision(root,job,read(decision),history=True)
 if [{k:x[k] for k in ('path','sha256','bytes','kind')} for x in state['files']]!=v['files'] or any(x.get('status')!='deleted' or safe(root,x['path']).exists() or not x.get('deleted_at') for x in state['files']):raise ValueError('Historical deletion receipt incomplete')
 return v

def tick(root,*,apply=True):
 root=Path(root).resolve()
 if not policy(root):return {'status':'disabled','sources':[]}
 result={'status':'ok','sources':[]}
 for p in sorted((root/'data/production_pipeline/sources').glob('*.json')):
  job=read(p)['job']
  try:
   if historical(root,job):continue
   result['sources'].append(run_one(root,job,apply=apply))
  except BlockingIOError:result['sources'].append({'source_sha256':job['source_sha256'],'status':'busy'})
  except (ValueError,OSError,RuntimeError) as e:result['sources'].append({'source_sha256':job['source_sha256'],'status':'retained','reason':str(e)[:300]})
 atomic_json(root/'data/production_pipeline/cleanup_status.json',result);return result
