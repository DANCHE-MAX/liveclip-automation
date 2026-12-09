"""Reconcile independently delivered ZIP batches into the existing cleanup ledger."""
import json,sqlite3
from pathlib import Path
from . import media_lifecycle as m
from .api_delivery_receipt import verify_message
from .doubao_audio import atomic_json
from .workflow_locks import hold_resources

def validate_items(root,items):
 for item in items:
  p=m.safe_path(root,item['path'])
  if p.is_relative_to(root/'data/material_worker'):raise ValueError('Protected material queue')
  receipt=root/'data/media_lifecycle/moves'/f'{m.ident(p)}.json'
  if receipt.exists():
   old=m.read(receipt)
   if old['sha256']!=item['sha256']:raise ValueError('Prior move identity changed')
   if old['status']=='deleted':continue
   if not p.exists() and old['status'] in ('moved','intent'):p=m.safe_path(root,old['destination'])
  if m.sha256(p)!=item['sha256']:raise ValueError('Media fingerprint changed')

def separate_missing_originals(root,items):
 kept=[];missing=[]
 for item in items:
  p=m.safe_path(root,item['path'])
  receipt=root/'data/media_lifecycle/moves'/f'{m.ident(p)}.json'
  if item.get('kind')=='原片' and not p.exists() and not receipt.exists():missing.append(item)
  else:kept.append(item)
 return kept,missing

def reconcile(root,owner):
 root=Path(root).resolve();owner=Path(owner).resolve()
 if not m.enabled(root):raise ValueError('Lifecycle disabled')
 done=owner/'cleanup_alignment.json'
 if done.exists() and m.read(done).get('status')=='staged':return m.read(done)
 packages=m.read(owner/'packages.json');result=m.read(owner/'delivery_result.json');verification=m.read(owner.parent/'verification.json')
 if result.get('status')!='complete' or len(result['packages'])!=len(packages):raise ValueError('Incomplete delivery')
 items=[];sources={};shas=set()
 # Reverify frozen raw messages, filenames, sender, recipient and ZIP identity.
 for i,p in enumerate(packages,1):
  proof=result['packages'][i-1]
  actual=verify_message({'ok':True,'data':m.read(owner/f'package_{i:02d}/readback.json')},proof['message_id'],proof['chat_id'],proof['sender_id'],filename=Path(p['path']).name)
  if actual['file_key']!=proof['file_key'] or p['sha256']!=proof['zip_sha256']:raise ValueError('Receipt mismatch')
  items.append({'path':p['path'],'sha256':p['sha256'],'kind':'ZIP','name':Path(p['path']).name})
  shas.update(c['sha256'] for c in p['manifest'])
 clips=verification['clips']
 if {c['sha256'] for c in clips}!=shas:raise ValueError('Clip set mismatch')
 for c in clips:items.append({'path':c['path'],'sha256':c['sha256'],'kind':'切片','name':Path(c['path']).name})
 with hold_resources(root,['clipping','delivery'],'reconcile_delivered_media'):
  db=root/'data/temporal_pilot/tasks.sqlite3'
  with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as conn:
   rows=[(json.loads(j),s) for j,s in conn.execute('select job,status from tasks')]
  for name in {c['source'] for c in clips}:
   matches=[(j,s) for j,s in rows if Path(j.get('source','')).name==name]
   if not matches or any(s not in ('complete','no_qualifying_clips') for j,s in matches):raise ValueError('Source has unfinished or unknown task: '+name)
   for j,s in matches:sources[j['source']]=j['source_sha256']
  for path,digest in sources.items():items.append({'path':path,'sha256':digest,'kind':'原片','name':Path(path).name})
  # Independent upload copies are mandatory while downstream work may remain.
  from .material_worker import Queue,ACCOUNT,PLAN
  q=Queue(root/'data/material_worker')
  for sha in shas:
   j=q.get(ACCOUNT+':'+PLAN+':'+sha)
   if not j or not Path(j['path']).is_relative_to(root/'data/material_worker/spool') or m.sha256(j['path'])!=sha:raise ValueError('Independent upload copy missing')
  items,missing=separate_missing_originals(root,items)
  atomic_json(owner/'missing_originals.json',{'status':'missing_before_cleanup','items':missing,'deleted_by_this_run':False,'cause':'unknown; not counted as deletion'})
  validate_items(root,items)
  with m.locked(root):
   for p in packages:
    record=root/'data/media_lifecycle/packages'/f"{m.ident(p['path'])}.json"
    value={'owner':str(owner),'archive':p['path'],'prefix':Path(p['path']).stem,'items':items if p==packages[0] else [],'delivered':False}
    if record.exists():
     old=m.read(record)
     if old['owner']!=str(owner) or old['archive']!=p['path']:raise ValueError('Provenance conflict')
    else:atomic_json(record,value)
  staged=m.stage(root,owner,[Path(p['path']) for p in packages],verified=True)
  atomic_json(done,staged|{'source_count':len(sources),'clip_count':len(shas),'zip_count':len(packages),'missing_originals':len(missing)})
  return m.read(done)
