"""Single-material additive tagging transaction; UI worker + official GET readback.

The worker must use the official account UI, never the unrelated EBP library.
A submitted/uncertain intent is readback-only on every subsequent run.
"""
import fcntl,json,re
from pathlib import Path
from .doubao_audio import atomic_json
from .post_upload import ACCOUNTS,now,WriteNotSent

class TagBlocked(RuntimeError):pass

class AutoTag:
 def __init__(self,path):self.path=Path(path)
 def run(self,target,read,add,observe=None):
  keys=('account','video_id','material_id','md5','sha256')
  if target.get('account') not in ACCOUNTS or not all(target.get(k) for k in keys):raise TagBlocked('invalid tag target')
  if not re.fullmatch('[0-9]+',str(target['material_id'])) or not re.fullmatch('[a-f0-9]{32}',target['md5']) or not re.fullmatch('[a-f0-9]{64}',target['sha256']):raise TagBlocked('invalid tag identity')
  self.path.parent.mkdir(parents=True,exist_ok=True)
  with self.path.with_suffix('.lock').open('a') as lock:
   fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
   state=json.loads(self.path.read_text()) if self.path.exists() else {'version':1,'items':{}}
   if state.get('version')!=1:raise TagBlocked('unknown tag ledger version')
   key=target['account']+':'+target['sha256'];entry=state['items'].setdefault(key,{'target':dict(target),'status':'new'})
   if entry['target']!=target:raise TagBlocked('persisted tag identity changed')
   def save():entry['updated_at']=now();atomic_json(self.path,state)
   def checked(allow_ui=False):
    result=read()
    if any(str(result.get(k))!=str(target[k]) for k in keys) or not result.get('request_id'):raise TagBlocked('official readback identity/evidence missing')
    tags=result.get('tags')
    if tags is None and allow_ui and observe is not None and entry['status']=='new':
     ui=observe(dict(target))
     if any(str(ui.get(k))!=str(target[k]) for k in keys) or not ui.get('evidence'):raise TagBlocked('UI preflight identity/evidence missing')
     tags=ui.get('tags');entry['ui_preflight']=ui
    if not isinstance(tags,list) or not all(isinstance(t,str) for t in tags):raise TagBlocked('tag state unknown; no write')
    return result,tags
   result,tags=checked(allow_ui=True)
   before=entry.setdefault('before_tags',list(tags))
   if not set(before).issubset(tags):raise TagBlocked('previous tags not retained')
   if '切片' in tags:
    entry.update(status='confirmed',readback=result);save();return entry
   if entry['status']!='new':raise TagBlocked('prior tag submission uncertain; readback only')
   entry.update(status='sending',intent_at=now());save()
   try:add(dict(target))
   except WriteNotSent:
    entry.setdefault('not_sent_intents',[]).append(entry.pop('intent_at'))
    entry.update(status='new',error='local control prevented submission');save();raise
   except Exception:
    entry.update(status='uncertain',error='tag worker failed; inspect readback');save();raise TagBlocked(entry['error']) from None
   try:
    result,tags=checked()
    if '切片' not in tags or not set(before).issubset(tags):raise TagBlocked('tag missing or previous tags lost after submission')
   except Exception:
    entry.update(status='uncertain');save();raise
   entry.update(status='confirmed',readback=result);save();return entry

def make_tagger(ledger_path,adapter,ui_add,ui_observe=None):
 """Bind an official UI worker to PostUpload's pre-plan tag hook.

 ui_add receives a frozen single-material identity; ui_observe supplies actual
 pre-write UI tags only when the official GET returned null. The official GET
 remains the sole final success evidence.
 """
 runner=AutoTag(ledger_path)
 def tagger(clip,account,found):
  import hashlib
  p=Path(clip['path'])
  if p.is_symlink() or not p.is_file():raise TagBlocked('invalid source file')
  content=p.read_bytes()
  if hashlib.sha256(content).hexdigest()!=clip['sha256'] or hashlib.md5(content).hexdigest()!=clip['md5']:raise TagBlocked('source fingerprint changed')
  if not found.get('material_id'):raise TagBlocked('material identity missing')
  target={'account':account,'sha256':clip['sha256'],'md5':clip['md5'],'video_id':clip['videos'][account],'material_id':str(found['material_id'])}
  def read():
   current=adapter.video(clip,account)
   return {**target,'video_id':current.get('id'),'material_id':str(current.get('material_id')),'md5':current.get('signature'),'tags':current.get('tags'),'request_id':current.get('request_id')}
  return runner.run(target,read,ui_add,observe=ui_observe)
 return tagger
