"""One verified export, two durable independent consumers. No network/model calls."""
import json,os,subprocess,time,sqlite3
from pathlib import Path
from .doubao_audio import atomic_json
from .export_delivery import enqueue as enqueue_zip,wakeup as wake_zip
from .material_worker import enqueue_candidate_export as enqueue_material,config,Queue,ACCOUNT,PLAN,job_admitted,admission_open
from .workflow_locks import check_control


def wake_material(root):
 root=Path(root).resolve()
 if root!=Path(__file__).resolve().parents[1]:return
 try:
  r=subprocess.run(['launchctl','kickstart',f'gui/{os.getuid()}/com.canotwait.liveclip.material-worker'],capture_output=True,text=True,timeout=10)
  value={'at':time.time(),'exit_code':r.returncode,'existing_service_only':True}
 except (OSError,subprocess.SubprocessError) as error:value={'at':time.time(),'error':type(error).__name__,'existing_service_only':True}
 atomic_json(root/'data/material_worker/export_wakeup.json',value)


def dispatch(job,clip):
 root=Path(job['root']).resolve();check_control(root)
 receipt=Path(job['output'])/'product_v1/candidate_publication'/f'{clip["id"]:02d}'/'downstream_dispatch.json'
 value={'source_sha256':job['source_sha256'],'clip_sha256':clip['sha256'],'candidate_id':clip['id'],'at':time.time()}
 # Register both sides before waking either consumer. ZIP failure must never
 # suppress material admission, and a paused/blocked platform never delays ZIP.
 for name,register in [('zip',lambda:enqueue_zip(root,job,clip,notify=False)),('material',lambda:enqueue_material(root,job,clip))]:
  try:value[name]=register() or {'status':'disabled'}
  except Exception as error:value[name]={'status':'error','reason':type(error).__name__+': '+str(error)[:300]}
 atomic_json(receipt,value)
 for name,wake,ready in [('zip',wake_zip,value['zip'].get('status') in ('ready','sending','reconcile')),('material',wake_material,value['material'].get('admitted'))]:
  if not ready:continue
  try:wake(root)
  except Exception as error:value[name]['wakeup_error']=type(error).__name__
 atomic_json(receipt,value);return value


def recover_material_exports(root):
 """Consumer-side crash recovery, restricted to already authorized source SHA."""
 root=Path(root).resolve();check_control(root);cfg=config(root)
 if not admission_open(cfg):return {'status':'disabled','admitted':0}
 db=root/'data/temporal_pilot/tasks.sqlite3'
 if not db.exists():return {'status':'idle','admitted':0}
 with sqlite3.connect('file:'+str(db)+'?mode=ro',uri=True) as connection:jobs=[json.loads(r[0]) for r in connection.execute('SELECT job FROM tasks')]
 q=Queue(root/'data/material_worker');admitted=0;errors=[]
 for job in jobs:
  try:
   if job.get('processor')!='speech_sentence_pause_v2':continue
   if job['source_sha256'] not in cfg.get('authorized_source_sha256',[]):
    from .production_pipeline import enrolled
    if not enrolled(root,job):continue
   out=Path(job['output'])/'product_v1'
  except (KeyError,ValueError,OSError) as error:
   errors.append({'source':job.get('source_sha256'),'reason':type(error).__name__+': '+str(error)[:250]});continue
  for manifest in out.glob('candidate_publication/*/delivery_manifest.json'):
   try:clips=json.loads(manifest.read_text()).get('clips',[])
   except (OSError,ValueError) as error:
    errors.append({'manifest':str(manifest),'reason':type(error).__name__});continue
   for clip in clips:
    key=None
    try:
     key=ACCOUNT+':'+PLAN+':'+clip['sha256'];latest=config(root);existing=q.get(key)
     if key in latest.get('isolated_keys',[]) or existing and (existing['status'] in ('complete','tag_complete') or job_admitted(latest,existing)):continue
     result=enqueue_material(root,job,clip);admitted+=int(result['admitted'])
    except Exception as error:errors.append({'key':key,'manifest':str(manifest),'reason':type(error).__name__+': '+str(error)[:250]})
 result={'status':'ok','admitted':admitted,'errors':errors,'at':time.time()};atomic_json(root/'data/material_worker/export_recovery.json',result);return result
