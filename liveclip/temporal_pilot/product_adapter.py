"""New-version Doubao pipeline, preserving legacy task identities and evidence."""
import json,subprocess,shutil,re
from pathlib import Path
import imageio_ffmpeg
from .gates import read,append_gate
from .discovery import check_execution
from liveclip.clipping_sop import digest,require_phase_gate
from liveclip.doubao_audio import atomic_json
from liveclip.doubao_text_asr import transcribe
from liveclip.doubao_product import select,classify,VERSION
from liveclip.product_review import review_candidate,verify_result
from liveclip.daily_clip_limit import DailyClipLimit

def execute(job,step):
 root=Path(job['root']);base=Path(job['output']);out=base/'product_v1';out.mkdir(exist_ok=True);check=lambda:check_execution(root)
 hold=out/'production_hold.json'
 if hold.exists():
  return {'status':'needs_reconciliation','reason':read(hold)['reason'],'hold':str(hold)}
 if job.get("processor")=="speech_sentence_pause_v2" and step in ("semantic","verify_semantic","review","verify_review"):
  from .sentence_adapter import execute as sentence_execute
  return sentence_execute(job,step)
 if step=='semantic':
  require_phase_gate(job['sop_state'],'semantic',job['source_sha256']);audio=base/'source_audio.wav'
  if not audio.exists():
   temp=base/'source_audio.partial.wav';subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-y','-i',job['source'],'-vn','-ac','1','-ar','16000',str(temp)],check=True);temp.replace(audio)
  transcribe(job['source'],audio,base/'doubao_asr',check);select(base/'doubao_asr/transcript.json',out,check)
  classify(out,check)
  return {'status':'ok'}
 if step=='verify_semantic':
  # Replay validators and exact cached requests, no new payment when completed.
  rows=select(base/'doubao_asr/transcript.json',out,check)
  artifacts=[base/'doubao_asr/transcript.json',out/'indexed_identity.json',out/'selection.json',out/'classification.json']
  append_gate(job['sop_state'],7,artifacts)
  return {'status':'ok' if any(r['kind']=='product' for r in rows) else 'no_qualifying_clips'}
 if step=='review':
  require_phase_gate(job['sop_state'],'review',job['source_sha256']);selection=read(out/'selection.json');transcript=read(base/'doubao_asr/transcript.json');results=[]
  for candidate in selection['candidates']:
   folder=out/f'candidate_{candidate["id"]:02d}'
   if (folder/'result.json').exists():r=read(folder/'result.json');verify_result(r);results.append(r);continue
   r=review_candidate(job,candidate,transcript,folder,check);results.append(r)
   atomic_json(out/'review_progress.json',{'processed':len(results),'total':len(selection['candidates']),'results':results})
   return {'status':'waiting_resource','reason':'Candidate checkpoint; continue remaining review'}
  atomic_json(out/'review_result.json',{'source_sha256':job['source_sha256'],'processor':VERSION,'processed':results,'accepted':[r for r in results if r['status']=='accepted']})
  return {'status':'ok'}
 if step=='verify_review':
  r=read(out/'review_result.json')
  if not r['accepted']:return {'status':'no_qualifying_clips'}
  for item in r['accepted']:verify_result(item)
  artifacts=[out/'review_result.json',*[Path(x['evidence'])/'verification.json' for x in r['accepted']]]
  append_gate(job['sop_state'],8,artifacts);return {'status':'ok'}
 if step=='export':
  require_phase_gate(job['sop_state'],'export',job['source_sha256']);review=read(out/'review_result.json');quota=DailyClipLimit(root/'data/daily_clip_exports.sqlite3');published=[];exportdir=out/'clips';exportdir.mkdir(exist_ok=True)
  for r in review['accepted']:
   verify_result(r);record=out/f'export_{r["id"]:02d}.json';key=job['id']+':product:'+str(r['id']);dest=exportdir/f'{r["id"]:02d}.mp4'
   if record.exists():
    existing=read(record)
    if existing['sha256']!=r['sha256'] or digest(existing['path'])!=r['sha256']:raise ValueError('Export identity changed')
    quota.complete(key,existing['quota_day'],[r['sha256']]);published.append(existing);continue
   check();reservation=quota.reserve(key,1)
   if not reservation['count']:return {'status':'waiting_quota'}
   if dest.exists():
    if digest(dest)!=r['sha256']:raise ValueError('Unknown exported content')
   else:
    temp=dest.with_suffix('.partial.mp4');shutil.copyfile(r['video'],temp);temp.replace(dest)
   from liveclip.media_lifecycle import enabled,layout,window_prefix,copy_exact
   cleanup_paths=[str(dest),r['video']]
   if enabled(root):
    managed=layout(root)/'切片'/f'{window_prefix(job["source"])}-切片{r["id"]:02d}-{r["title"]}.mp4'
    copy_exact(root.resolve(),dest.resolve(),managed);dest=managed
   item={'cleanup_paths':cleanup_paths,'id':r['id'],'title':r['title'],'path':str(dest),'sha256':r['sha256'],'source_start':r['start'],'source_end':r['end'],'duration':r['duration'],'similarity':r['similarity'],'quota_day':reservation['day']}
   atomic_json(record,item);quota.complete(key,reservation['day'],[r['sha256']]);published.append(item)
  atomic_json(out/'delivery_manifest.json',{'source_sha256':job['source_sha256'],'clips':published});append_gate(job['sop_state'],9,[out/'delivery_manifest.json',*[Path(c['path']) for c in published]])
  from liveclip.material_worker import enqueue_verified_exports
  enqueue_verified_exports(root,[{**c,'published_at':(out/f"export_{c['id']:02d}.json").stat().st_mtime} for c in published],str(out/'delivery_manifest.json'))
  return {'status':'ok'}
 if step=='register':
  from liveclip.large_cloud_delivery import build_topic_zip,deliver
  if (out/'delivery/media_staged.json').exists() and read(out/'delivery/media_staged.json').get('status')=='staged':
   receipts=read(out/'delivery/delivery_result.json');return {'status':'complete','delivery':str(out/'delivery/delivery_result.json'),'packages':len(receipts['packages'])}
  manifest=read(out/'delivery_manifest.json');selection=read(out/'selection.json');lookup={c['id']:c for c in read(out/'classification.json')['assignments']};groups={}
  for clip in manifest['clips']:
   verify_result(read(out/f'candidate_{clip["id"]:02d}/result.json'));category=lookup[clip['id']]['category'];groups.setdefault(category,[]).append(clip)
  from liveclip.media_lifecycle import window_prefix
  prefix=window_prefix(job['source'])
  folder=out/'delivery';folder.mkdir(exist_ok=True);packages=[]
  for i,(category,clips) in enumerate(groups.items(),1):
   name=f'{prefix}-第{i}包共{len(groups)}包-切片{len(clips)}-{category}.zip';packages.append(build_topic_zip(folder/name,job['source'],clips,category))
  mp=folder/'package_manifest.json';contents={'version':job.get('processor',VERSION),'source_sha256':job['source_sha256'],'packages':packages}
  if mp.exists() and read(mp)!=contents:raise ValueError('Delivery manifest changed')
  atomic_json(mp,contents);config=read(root/'config/feishu_large_cloud_delivery.json');config['allowed_manifest']=str(mp.relative_to(root));cp=folder/'cloud_config.json'
  if cp.exists() and read(cp)!=config:raise ValueError('Delivery config changed')
  atomic_json(cp,config)
  from liveclip.batch_delivery import batch_mode
  if batch_mode(root):return {'status':'complete','clips':len(manifest['clips']),'packages':len(packages),'delivery_pending_batch':True}
  # Different lock domain; clipping remains serial while this job publishes.
  receipts=deliver(root,cp,mp)
  return {'status':'complete','clips':len(manifest['clips']),'packages':len(receipts),'delivery':str(folder/'delivery_result.json')}
 raise ValueError('Unknown product stage')
