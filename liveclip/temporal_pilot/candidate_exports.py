"""Candidate-local SOP 8/9 publication; never completes the parent or sends media.

Uses the same export identity/quota records as the final source export stage.
A pending sibling remains pending. ZIP and platform queues start on SOP9.
"""
import json,shutil
from pathlib import Path
from .gates import read,append_gate
from liveclip.clipping_sop import require_phase_gate,digest,VERSION as SOP_VERSION
from liveclip.doubao_audio import atomic_json
from liveclip.daily_clip_limit import DailyClipLimit,day_of
from liveclip.sentence_production import verify_result

def export_one(job,out,result,check):
 out=Path(out);root=Path(job['root']);r=result
 verify_result(r);check()
 quota=DailyClipLimit(root/'data/daily_clip_exports.sqlite3');key=job['id']+':product:'+str(r['id'])
 record=out/f'export_{r["id"]:02d}.json';exportdir=out/'clips';exportdir.mkdir(exist_ok=True)
 if record.exists():
  item=read(record)
  if item['sha256']!=r['sha256'] or digest(item['path'])!=r['sha256']:raise ValueError('Export identity changed')
  quota.complete(key,item['quota_day'],[r['sha256']]);return item
 intent=out/f'export_{r["id"]:02d}_intent.json';dest=exportdir/f'{r["id"]:02d}.mp4'
 previous=None
 if intent.exists():
  i=read(intent)
  if (i.get('job_id'),i.get('id'),i.get('sha256'))!=(job['id'],r['id'],r['sha256']):raise ValueError('Export intent identity changed')
  previous=i.get('quota_day')
 if previous and previous!=day_of():
  if dest.exists():
   with quota.db() as db:row=db.execute('SELECT count,status FROM reservations WHERE day=? AND run=?',(previous,key)).fetchone()
   if not row or row[0]!=1 or row[1]=='uncertain':raise ValueError('Prior publication quota requires reconciliation')
   reservation={'day':previous,'count':row[0],'status':row[1]}
  else:
   reservation=quota.retarget(key,previous)
   atomic_json(out/f'export_{r["id"]:02d}_quota_retarget.json',{'from_day':previous,'to_day':reservation['day'],'sha256':r['sha256']})
 else:reservation=quota.reserve(key,1)
 if reservation.get('status')=='uncertain':raise ValueError('Uncertain export quota requires reconciliation')
 # A full new day has no reservation: do not keep pointing to the closed old
 # one. Subsequent attempts reserve on the current publication day normally.
 atomic_json(intent,{'job_id':job['id'],'id':r['id'],'sha256':r['sha256'],'quota_day':reservation['day'] if reservation['count'] else None})
 if not reservation['count']:return None
 if dest.exists():
  if digest(dest)!=r['sha256']:raise ValueError('Unknown exported content')
 else:
  temp=dest.with_suffix('.partial.mp4');shutil.copyfile(r['video'],temp)
  if digest(temp)!=r['sha256']:raise ValueError('Export copy changed')
  temp.replace(dest)
 from liveclip.media_lifecycle import enabled,layout,window_prefix,copy_exact
 cleanup_paths=[str(dest),r['video']]
 if enabled(root):
  managed=layout(root)/'切片'/f'{window_prefix(job["source"])}-切片{r["id"]:02d}-{r["title"]}.mp4'
  copy_exact(root.resolve(),dest.resolve(),managed);dest=managed
 item={'cleanup_paths':cleanup_paths,'id':r['id'],'title':r['title'],'path':str(dest),'sha256':r['sha256'],'source_start':r['start'],'source_end':r['end'],'duration':r['duration'],'similarity':r['similarity'],'quota_day':reservation['day']}
 atomic_json(record,item);quota.complete(key,reservation['day'],[r['sha256']]);return item

def published_result_path(job,out,candidate_id):
 """Resolve the immutable SOP8 binding, including an explicit recovered verdict."""
 from .contracts import local_file
 out=Path(out);folder=out/'candidate_publication'/f'{candidate_id:02d}'
 binding=read(folder/'binding.json')
 path=local_file(binding.get('result_path',str(out/f'candidate_{candidate_id:02d}/result.json')),Path(job['root']).resolve())
 if (binding.get('job_id'),binding.get('candidate_id'),binding.get('source_sha256'),binding.get('result_sha256'))!=(job['id'],candidate_id,job['source_sha256'],digest(path)):
  raise ValueError('Candidate publication result binding changed')
 return path

def publish(job,out,result,check,*,result_path=None):
 """Fork real verified 1–7 evidence; never append partial proof to parent SOP."""
 out=Path(out);check();verify_result(result)
 if result.get('source_sha256')!=job['source_sha256']:raise ValueError('Candidate source identity differs')
 from .contracts import local_file
 recovered=result_path is not None
 result_path=local_file(str(result_path or out/f'candidate_{result["id"]:02d}/result.json'),Path(job['root']).resolve())
 if read(result_path)!=result:raise ValueError('Publication result differs from frozen evidence')
 require_phase_gate(job['sop_state'],'review',job['source_sha256'])
 parent=read(job['sop_state']);folder=out/'candidate_publication'/f'{result["id"]:02d}';folder.mkdir(parents=True,exist_ok=True)
 journal=folder/'steps.json';inherited={'version':SOP_VERSION,'status':'running','steps':parent['steps'][:7]}
 if journal.exists():
  if read(journal)['steps'][:7]!=inherited['steps']:raise ValueError('Candidate inherited SOP changed')
 else:atomic_json(journal,inherited)
 binding=folder/'binding.json';value={'source_sha256':job['source_sha256'],'job_id':job['id'],'candidate_id':result['id'],'result_sha256':digest(result_path),'parent_steps':str(Path(job['sop_state']).resolve())}
 if recovered:value['result_path']=str(result_path)
 if binding.exists():
  if read(binding)!=value:raise ValueError('Candidate publication identity changed')
 else:atomic_json(binding,value)
 append_gate(journal,8,[binding,result_path])
 require_phase_gate(journal,'export',job['source_sha256'])
 item=export_one(job,out,result,check)
 if item is None:return {'status':'waiting_quota'}
 manifest=folder/'delivery_manifest.json';payload={'source_sha256':job['source_sha256'],'candidate_id':result['id'],'clips':[item],'source_processing_complete':False}
 if manifest.exists() and read(manifest)!=payload:raise ValueError('Candidate manifest changed')
 atomic_json(manifest,payload);append_gate(journal,9,[manifest,Path(item['path'])])
 from liveclip.export_fanout import dispatch
 dispatch(job,item)
 return {'status':'ok','manifest':str(manifest),'clips':1}
