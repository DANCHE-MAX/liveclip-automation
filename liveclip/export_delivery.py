"""Durable export-ready ZIP queue. No model calls and no media cleanup.

An entry is bound to an admitted job, candidate SOP9, published hash/quota and
fixed recipient. Existing cloud upload/send intents remain the write authority.
"""
import fcntl,json,os,re,subprocess,time,zipfile,hashlib
from contextlib import contextmanager
from pathlib import Path
from .doubao_audio import atomic_json
from .clipping_sop import digest,require_phase_gate,REQUIRED_CHECKS
from .large_cloud_delivery import read,build_topic_zip,deliver
VERSION='export_ready_zip_v1'


def policy(root):
 p=Path(root)/'config/export_delivery.json'
 if not p.exists():return None
 v=read(p)
 if v.get('version')!=VERSION or not v.get('authorization') or any(not v.get(k) for k in ('chat_id','app_id')):raise ValueError('Invalid mandatory export delivery policy')
 cfg=read(Path(root)/'config/feishu_large_cloud_delivery.json')
 if cfg.get('enabled') is not True or any(cfg.get(k)!=v[k] for k in ('chat_id','app_id')):raise ValueError('Export delivery recipient changed or channel disabled')
 return v


def directory(root):
 p=Path(root)/'data/export_delivery';p.mkdir(parents=True,exist_ok=True);return p


@contextmanager
def lock(root,name,nonblocking=False):
 with (directory(root)/(name+'.lock')).open('a') as f:
  fcntl.flock(f,fcntl.LOCK_EX|(fcntl.LOCK_NB if nonblocking else 0));yield


def index(root):
 p=directory(root)/'index.json'
 if p.exists():
  value=read(p)
  if value.get('version')!=VERSION or not isinstance(value.get('jobs'),dict):raise ValueError('Export delivery index invalid')
  return value
 if list((directory(root)/'jobs').glob('*/package_manifest.json')):raise ValueError('Export delivery index missing; reconcile existing packages')
 return {'version':VERSION,'next_number':1,'jobs':{}}


def update(root,sha,**values):
 with lock(root,'index'):
  value=index(root);row=value['jobs'][sha];row.update(values);atomic_json(directory(root)/'index.json',value)
 return row


def validate_publication(root,job,clip):
 """Independent local proof. A directory or an accepted flag alone is not enough."""
 from .temporal_pilot.contracts import parse_job
 from .temporal_pilot.store import Store
 from .temporal_pilot.runner import validate_source
 from .sentence_production import verify_result
 from .clip_only_delivery import authorization
 root=Path(root).resolve();omission=authorization(root,job,clip)
 normalized=parse_job(job if not omission else job|{'source':clip['path']},root)
 if omission:
  original=Path(job['source'])
  if not original.is_absolute() or original.resolve()!=original or not original.is_relative_to(root) or any(p.is_symlink() for p in (original,*original.parents)):raise ValueError('Unsafe omitted source path')
  normalized['source']=job['source']
 if normalized!=job or Store(root).get(job['id'])['job']!=job:raise ValueError('Export job is not exactly admitted')
 if omission:
  from .temporal_pilot.runner import validate_source_journal
  validate_source_journal(job['sop_state'],job['source_sha256'])
  import sqlite3
  with sqlite3.connect('file:'+job['registry']+'?mode=ro',uri=True) as db:
   registered=db.execute("SELECT 1 FROM windows WHERE path=? AND sha256=? AND status='complete'",(job['source'],job['source_sha256'])).fetchone()
  if not registered:raise ValueError('Omitted original lacks complete historical registration')
 else:validate_source(job)
 out=Path(job['output'])/'product_v1';record=out/f'export_{clip["id"]:02d}.json'
 if read(record)!=clip or digest(clip['path'])!=clip['sha256']:raise ValueError('Published export identity changed')
 from .temporal_pilot.candidate_exports import published_result_path
 result=read(published_result_path(job,out,clip['id']))
 if omission:verify_result(result,source_omission=job)
 else:verify_result(result)
 if result.get('id')!=clip['id']:raise ValueError('Candidate export ID differs')
 if result['source_sha256']!=job['source_sha256'] or result['sha256']!=clip['sha256']:raise ValueError('Candidate/source export binding differs')
 folder=out/'candidate_publication'/f'{clip["id"]:02d}';journal=folder/'steps.json'
 require_phase_gate(journal,'export',job['source_sha256']);state=read(journal)
 if len(state['steps'])!=9 or state.get('status')=='failed':raise ValueError('Candidate SOP9 incomplete')
 row=state['steps'][8]
 if row['step']!=9 or not set(REQUIRED_CHECKS[9])<=row['checks'].keys() or any(v is not True for v in row['checks'].values()):raise ValueError('Candidate export checks incomplete')
 expected_proofs={str((folder/'delivery_manifest.json').resolve()),str(Path(clip['path']).resolve())}
 if {str(Path(p['path']).resolve()) for p in row['artifacts']}!=expected_proofs:raise ValueError('Candidate SOP9 missing publication/media evidence')
 for proof in row['artifacts']:
  p=Path(proof['path'])
  if p.is_symlink() or not p.is_file() or digest(p)!=proof['sha256']:raise ValueError('Candidate SOP9 evidence changed')
 manifest=read(folder/'delivery_manifest.json')
 if manifest.get('source_sha256')!=job['source_sha256'] or manifest.get('candidate_id')!=clip['id'] or manifest.get('clips')!=[clip]:raise ValueError('Candidate publication manifest differs')
 import sqlite3
 with sqlite3.connect('file:'+str(root/'data/daily_clip_exports.sqlite3')+'?mode=ro',uri=True) as db:
  counted=db.execute('SELECT day,run FROM clips WHERE sha=?',(clip['sha256'],)).fetchone()
 if counted!=(clip['quota_day'],job['id']+':product:'+str(clip['id'])):raise ValueError('Export quota proof missing')
 return job,clip


def wakeup(root):
 """Wake the existing independent sender; never add a timer or hold clipping."""
 root=Path(root).resolve()
 if root!=Path(__file__).resolve().parents[1]:return
 target=f'gui/{os.getuid()}/com.canotwait.liveclip.batch-delivery'
 r=subprocess.run(['launchctl','kickstart',target],capture_output=True,text=True,timeout=10)
 atomic_json(directory(root)/'wakeup.json',{'at':time.time(),'exit_code':r.returncode,'existing_service_only':True})


def enqueue(root,job,clip,*,notify=True):
 root=Path(root).resolve();cfg=policy(root)
 if cfg is None:return None
 validate_publication(root,job,clip);sha=clip['sha256']
 if not re.fullmatch('[a-f0-9]{64}',sha):raise ValueError('Invalid exported SHA')
 with lock(root,'index'):
  value=index(root);existing=value['jobs'].get(sha)
  if existing:
   if (existing['job'],existing['candidate_id'])!=(job,clip['id']):raise ValueError('Content hash already owned by a different delivery')
   return existing
  # A pre-existing source package is already an owner, even before its send.
  old=Path(job['output'])/'product_v1/delivery/package_manifest.json'
  if old.exists():raise ValueError('Source has a legacy package owner; reconcile without repackaging')
  number=value['next_number'];value['next_number']+=1
  entry={'job':job,'clip_sha256':sha,'candidate_id':clip['id'],'number':number,'status':'ready','created_at':time.time(),'authorization':cfg['authorization'],'recipient':{k:cfg[k] for k in ('chat_id','app_id')}}
  value['jobs'][sha]=entry;atomic_json(directory(root)/'index.json',value)
 if notify:wakeup(root)
 return entry


def validate_entry(root,entry):
 cfg=policy(root)
 if cfg is None or entry['recipient']!={k:cfg[k] for k in ('chat_id','app_id')}:raise ValueError('Export recipient policy differs')
 job=entry['job'];record=Path(job['output'])/'product_v1'/f'export_{entry["candidate_id"]:02d}.json';clip=read(record)
 if clip['sha256']!=entry['clip_sha256']:raise ValueError('Queued clip hash differs')
 return validate_publication(root,job,clip)


def prepare(root,entry):
 root=Path(root).resolve();job,clip=validate_entry(root,entry);folder=directory(root)/'jobs'/entry['clip_sha256'];folder.mkdir(parents=True,exist_ok=True)
 from .media_lifecycle import window_prefix
 assignments=read(Path(job['output'])/'product_v1/classification.json')['assignments'];matches=[x['category'] for x in assignments if x['id']==clip['id']]
 if len(matches)!=1:raise ValueError('Export theme classification missing')
 from .clip_only_delivery import authorization,build as build_clip_only
 omitted=authorization(root,job,clip)
 topic=matches[0];name=f'{window_prefix(job["source"])}-第{entry["number"]}包-切片1-{topic}'+('-原片已删除' if omitted else '')+'.zip'
 package=build_clip_only(root,folder/name,job,clip,topic) if omitted else build_topic_zip(folder/name,job['source'],[clip],topic)
 manifest={'delivery_contract':VERSION,'job_id':job['id'],'clip_sha256':clip['sha256'],'source_sha256':job['source_sha256'],'packages':[package]}
 mp=folder/'package_manifest.json';cp=folder/'cloud_config.json';config=read(root/'config/feishu_large_cloud_delivery.json')|{'allowed_manifest':str(mp.relative_to(root))}
 for path,data in ((mp,manifest),(cp,config)):
  if path.exists() and read(path)!=data:raise ValueError('Frozen immediate ZIP/config changed')
  atomic_json(path,data)
 return cp,mp


def require_export_package(root,manifest_path,config,manifest):
 """Narrow replacement for whole-batch gate; no caller-controlled bypass flag."""
 root=Path(root).resolve();sha=manifest.get('clip_sha256');entry=index(root)['jobs'].get(sha)
 if not entry:raise ValueError('Immediate package not in authorized export queue')
 job,clip=validate_entry(root,entry);folder=directory(root)/'jobs'/sha
 if Path(manifest_path)!=folder/'package_manifest.json' or manifest.get('delivery_contract')!=VERSION or manifest.get('job_id')!=job['id'] or manifest.get('source_sha256')!=job['source_sha256']:raise ValueError('Immediate ZIP job/path differs')
 if read(folder/'package_manifest.json')!=manifest or read(folder/'cloud_config.json')!=config:raise ValueError('Immediate ZIP frozen inputs differ')
 authoritative=read(root/'config/feishu_large_cloud_delivery.json')|{'allowed_manifest':str(Path(manifest_path).relative_to(root))}
 if config!=authoritative or len(manifest['packages'])!=1:raise ValueError('Immediate ZIP channel or package set differs')
 package=manifest['packages'][0];inventory=verify_archive(package,job,clip)
 if inventory.get('source_sha256')!=job['source_sha256'] or [c['sha256'] for c in inventory['clips']]!=[clip['sha256']] or package.get('clip_count')!=1:raise ValueError('Immediate ZIP contains a different clip/source')
 return entry


def verify_receipt(root,entry):
 cfg=read(Path(root)/'config/clip_progress.json')
 if any(cfg.get(k)!=entry['recipient'][k] for k in ('chat_id','app_id')):raise ValueError('Delivery feedback recipient differs')
 from .requested_media_cleanup import historical_delivery
 historical=historical_delivery(root,entry['job'],entry['clip_sha256'],entry['recipient'])
 if historical:return historical
 from .acquisition_feedback import verify_zip_folder
 folder=directory(root)/'jobs'/entry['clip_sha256']
 require_export_package(Path(root).resolve(),folder/'package_manifest.json',read(folder/'cloud_config.json'),read(folder/'package_manifest.json'))
 return verify_zip_folder(Path(root),directory(root)/'jobs'/entry['clip_sha256'],entry['job']['source_sha256'],[entry['clip_sha256']],cfg)


def scan_exports(root):
 """Catch a crash between publication and enqueue; never revisit delivered history."""
 root=Path(root).resolve();cfg=policy(root)
 if cfg is None:return 0
 from .temporal_pilot.store import Store
 import sqlite3
 p=root/'data/temporal_pilot/tasks.sqlite3'
 if not p.exists():return 0
 with sqlite3.connect('file:'+str(p)+'?mode=ro',uri=True) as db:jobs=[json.loads(r[0]) for r in db.execute('SELECT job FROM tasks')]
 added=0
 for job in jobs:
  if job.get('processor')!='speech_sentence_pause_v2':continue
  for p in (Path(job['output'])/'product_v1').glob('export_[0-9][0-9].json'):
   if p.stat().st_mtime<cfg['activated_at'] and job['source_sha256'] not in cfg['initial_source_sha256']:continue
   clip=read(p)
   if clip['sha256'] in index(root)['jobs']:continue
   try:enqueue(root,job,clip);added+=1
   except (OSError,ValueError,RuntimeError) as error:
    audit=directory(root)/'scan_errors'/f'{clip["sha256"]}.json'
    atomic_json(audit,{'export_record':str(p),'reason':type(error).__name__+': '+str(error)[:300],'at':time.time()})
 return added


def tick(root,maximum=2):
 root=Path(root).resolve()
 if policy(root) is None:return {'status':'disabled','sent':0}
 from .workflow_locks import check_control
 check_control(root)
 with lock(root,'dispatch',True):
  scan_exports(root);rows=sorted(index(root)['jobs'].values(),key=lambda x:x['number']);sent=0;isolated=[]
  for entry in rows:
   if sent>=maximum:break
   if entry['status'] not in ('ready','sending','reconcile'):continue
   sha=entry['clip_sha256'];check_control(root)
   try:
    cp,mp=prepare(root,entry);update(root,sha,status='sending',attempt_started_at=time.time())
    deliver(root,cp,mp);proofs=verify_receipt(root,entry)
    update(root,sha,status='sent',readback=proofs,sent_at=time.time());sent+=1
   except BlockingIOError:
    update(root,sha,status='ready');break
   except Exception as error:
    # The cloud Journal keeps exact write intents. No automatic repeat when an
    # outcome is unknown. Other ready entries remain independently eligible.
    journal=directory(root)/'jobs'/sha/'cloud_01'
    reads=entry.get('readback_retries',0)
    from .large_cloud_delivery import CLIError
    intents=list(journal.glob('*_intent.json'))
    safe=(bool(intents) or (journal.parent/'package_manifest.json').exists()) and all(p.with_name(p.name.replace('_intent.json','.json')).exists() for p in intents) and not isinstance(error,(ValueError,CLIError))
    state='reconcile' if safe and reads<3 else 'isolated'
    update(root,sha,status=state,reason=type(error).__name__+': '+str(error)[:350],isolated_at=time.time(),readback_retries=reads+int(safe));isolated.append(sha)
  result={'status':'ok','sent':sent,'isolated':isolated};atomic_json(directory(root)/'status.json',result);return result


def source_receipts(root,job,hashes):
 from .dual_delivery_cleanup import historical
 cleaned=historical(root,job)
 if cleaned:
  if list(hashes)!=cleaned['clips']:raise ValueError('Historical ZIP set differs')
  return cleaned['zip_proofs']
 value=index(root);messages=[]
 for sha in hashes:
  entry=value['jobs'].get(sha)
  if not entry or entry['job']!=job or entry['status']!='sent':raise ValueError('ZIP export delivery not confirmed: '+sha[:16])
  messages+=verify_receipt(root,entry)
 return messages


def register_source(root,job,clips):
 for clip in clips:enqueue(root,job,clip)
 path=Path(job['output'])/'product_v1/export_zip_registration.json';v={'version':VERSION,'source_sha256':job['source_sha256'],'clips':[c['sha256'] for c in clips]}
 if path.exists() and read(path)!=v:raise ValueError('Source export delivery set changed')
 atomic_json(path,v)
 try:proofs=source_receipts(root,job,v['clips'])
 except ValueError:return {'status':'waiting_resource','reason':'Verified exports already queued for immediate ZIP delivery'}
 return {'status':'complete','clips':len(clips),'packages':len(proofs),'immediate_zip_delivery':True}


def verify_archive(package,job,clip):
 """Immediate delivery always verifies real ZIP bytes, never a retained inventory."""
 path=Path(package['path'])
 if path.is_symlink() or not path.is_file() or digest(path)!=package['sha256'] or path.stat().st_size!=package['size']:raise ValueError('Immediate ZIP bytes/size changed')
 with zipfile.ZipFile(path) as archive:
  inventory=json.loads(archive.read('交付清单.json'));files=inventory['files'];names=archive.namelist()
  if type(package.get('source_included',True)) is not bool or type(inventory.get('source_included',True)) is not bool or package.get('source_included',True)!=inventory.get('source_included',True):raise ValueError('ZIP original disclosure differs from actual inventory')
  omitted=inventory.get('source_included') is False
  if omitted:
   from .clip_only_delivery import authorization
   auth=authorization(job['root'],job,clip)
   if not auth or inventory.get('source_availability')!='permanently_deleted' or inventory.get('source_omission_authorization')!=auth or package.get('source_included') is not False or package.get('source_omission_authorization')!=auth:raise ValueError('Unauthorized missing original in ZIP')
  expected=1 if omitted else 2
  if len(files)!=expected or len(names)!=expected+1 or len(set(names))!=expected+1 or set(names)!={r['name'] for r in files}|{'交付清单.json'}:raise ValueError('Immediate ZIP has unreviewed or missing entries')
  original=[f for f in files if f['name'].startswith('原片/')];clips=[f for f in files if f['name'].startswith('切片/')]
  if len(original)!=(0 if omitted else 1) or len(clips)!=1 or (not omitted and original[0]['sha256']!=job['source_sha256']) or clips[0]['sha256']!=clip['sha256']:raise ValueError('Immediate ZIP source/clip identity differs')
  if inventory.get('source_sha256')!=job['source_sha256'] or inventory.get('clip_count')!=1 or inventory.get('topic')!=package['topic'] or [c['sha256'] for c in inventory['clips']]!=[clip['sha256']]:raise ValueError('Immediate ZIP manifest differs')
  for row in files:
   if '..' in Path(row['name']).parts or archive.getinfo(row['name']).file_size!=row['size']:raise ValueError('Invalid ZIP entry path/size')
   h=hashlib.sha256()
   with archive.open(row['name']) as stream:
    for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
   if h.hexdigest()!=row['sha256']:raise ValueError('Immediate ZIP entry bytes differ')
 return inventory
