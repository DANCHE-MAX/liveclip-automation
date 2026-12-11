"""Official API adapter for a single authorized destination; UI only for tags."""
import json,urllib.request,uuid
from pathlib import Path
from .material_worker import ACCOUNT,PLAN,config,job_admitted
from .post_upload import OfficialAdapter,PostUpload,Blocked,WriteNotSent
from .qianchuan_auth import load_service,verified_token,APP_ID
from .auto_tag import AutoTag
from .material_retention import create_adapter

class Backend:
 def __init__(self,root,browser):self.root=Path(root);self.browser=browser
 def preflight(self,j):
  self.writable(j)
  return self.readonly_preflight(j)
 def readonly_preflight(self,j):
  if (j['account'],j['plan'])!=(ACCOUNT,PLAN):raise Blocked('Scope mismatch')
  self.browser.login_check()
  with urllib.request.urlopen('http://127.0.0.1:8081/health',timeout=10) as r:health=json.load(r)
  # The deployed bridge exposes app_id; do not accept a different credential service.
  if health.get('ok') is not True or str(health.get('app_id'))!=APP_ID:raise Blocked('Credential bridge health/application mismatch')
  self.api=create_adapter(self.root,verified_token(load_service(),[ACCOUNT]))
  if j.get('operation')!='upload_tag_only':return self.detail(j)
 def upload_backend(self):
  # Called on the coordinator after health/probe; no Playwright in pool threads.
  child=Backend(self.root,None);child.api=OfficialAdapter(self.api.token)
  return child
 def upload_preflight(self,j):
  if not config(self.root).get('enabled'):raise Blocked('Material worker paused')
  if (j['account'],j['plan'])!=(ACCOUNT,PLAN):raise Blocked('Scope mismatch')
 def clip(self,j):return {**j,'videos':{ACCOUNT:j['video_id']}}
 def lookup(self,j):
  r=self.api._request('/open_api/v1.0/qianchuan/video/get/',{'advertiser_id':ACCOUNT,'filtering':{'signatures':[j['md5']]},'page':1,'page_size':100})
  d=r['data'];rows=d.get('list');p=d.get('page_info') or {}
  if not isinstance(rows,list) or p.get('page')!=1 or p.get('total_page') not in (0,1):raise Blocked('Library pagination incomplete')
  if p.get('total_number',p.get('total_num'))!=len(rows):raise Blocked('Library count mismatch')
  if any(x.get('signature')!=j['md5'] for x in rows) or len(rows)>1:raise Blocked('Library signature ambiguous')
  if not rows:
   import sqlite3
   history=self.root/'data/library_upload/queue.sqlite3'
   if history.exists():
    with sqlite3.connect(history.resolve().as_uri()+'?mode=ro',uri=True) as db:
     previous=db.execute('SELECT status FROM tasks WHERE account=? AND sha256=?',(ACCOUNT,j['sha256'])).fetchone()
    if previous and previous[0] not in ('pending',):raise Blocked('Prior upload ledger exists but official lookup is empty; reconcile only')
  return {**rows[0],'request_id':r['request_id']} if rows else None
 def writable(self,j=None):
  from .workflow_locks import check_control
  from .production_pipeline import policy
  check_control(self.root);cfg=config(self.root)
  if not cfg.get('enabled') or cfg.get('production_only') and not policy(self.root):raise Blocked('Material worker paused')
  if j is not None and ((j['account'],j['plan'])!=(ACCOUNT,PLAN) or not job_admitted(cfg,j)):raise Blocked('Material authorization revoked or isolated')
 def write_guard(self,j):
  try:self.writable(j)
  except Exception as e:raise WriteNotSent(type(e).__name__+': local control stopped request') from None
 def upload(self,j):
  self.write_guard(j)
  boundary='----Liveclip'+uuid.uuid4().hex;body=bytearray()
  for k,v in {'advertiser_id':ACCOUNT,'upload_type':'UPLOAD_BY_FILE','video_signature':j['md5'],'filename':'直播切片_'+j['sha256'][:16]+'.mp4'}.items():body.extend(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+k+'"\r\n\r\n'+v+'\r\n').encode())
  body.extend(('--'+boundary+'\r\nContent-Disposition: form-data; name="video_file"; filename="clip.mp4"\r\nContent-Type: video/mp4\r\n\r\n').encode());body.extend(Path(j['path']).read_bytes());body.extend(('\r\n--'+boundary+'--\r\n').encode())
  req=urllib.request.Request('https://ad.oceanengine.com/open_api/2/file/video/ad/',data=bytes(body),headers={'Access-Token':self.api.token,'Content-Type':'multipart/form-data; boundary='+boundary},method='POST')
  with self.api.pacer.request() as slot:
   slot.describe('POST','/open_api/2/file/video/ad/','material_worker')
   self.write_guard(j)
   with urllib.request.urlopen(req,timeout=90) as response:r=json.load(response)
   slot.result(r)
  return r
 def tag(self,j):
  target={k:j[k] for k in ('account','sha256','md5','video_id','material_id')}
  def read():
   r=self.api.video(self.clip(j),ACCOUNT)
   return {**target,'video_id':r.get('id'),'material_id':str(r.get('material_id')),'md5':r.get('signature'),'tags':r.get('tags'),'request_id':r.get('request_id')}
  initial=self.api.video(self.clip(j),ACCOUNT)
  # A prior uncertain submission is never prepared/submitted again.
  ledger=self.root/'data/material_worker/tags.json'
  old=json.loads(ledger.read_text()).get('items',{}).get(ACCOUNT+':'+j['sha256']) if ledger.exists() else None
  prepared=None
  if '切片' not in (initial.get('tags') or []) and (not old or old['status']=='new'):
   prepared=self.browser.prepare({**target,'filename':initial.get('filename')},initial.get('tags'))
  def add(t):
   self.write_guard(j);self.browser.submit({**t,'filename':initial.get('filename')})
  return AutoTag(ledger).run(target,read,add,observe=lambda t:{**t,'tags':prepared['tags'],'evidence':prepared['evidence']})
 def detail(self,j):
  r=PostUpload._detail(self.api,ACCOUNT,PLAN,j.get('before_ids',[]))
  if not (str(r.get('ad_id'))==PLAN and r.get('status') in ('DELIVERY_OK','LIVE_ROOM_OFF') and r.get('opt_status')=='ENABLE' and r.get('marketing_goal')=='LIVE_PROM_GOODS') or not r.get('request_id'):
   error=Blocked('Target plan paused, changed or incomplete; no resume')
   error.plan_state={k:r.get(k) for k in ('ad_id','status','opt_status','marketing_goal','request_id')}
   raise error
  return r
 def membership(self,j):
  r=self.api._request('/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/',{'advertiser_id':ACCOUNT,'ad_id':PLAN,'filtering':{'material_type':'VIDEO','material_select_type':'CUSTOM','material_status':'ALL','search_keyword':j['material_id']},'page':1,'page_size':100})
  d=r['data'];rows=d.get('ad_material_infos');p=d.get('page_info') or {}
  if rows==[] and p.get('page')==1 and p.get('total_page')==0 and p.get('total_number',0)==0:return False
  if not isinstance(rows,list) or p.get('page')!=1 or p.get('total_page')!=1 or p.get('total_number')!=len(rows):raise Blocked('Exact membership coverage unknown')
  if len(rows)!=1:raise Blocked('Membership ambiguous')
  row=rows[0];video=(row.get('material_info') or {}).get('video_material') or {}
  if str(video.get('material_id'))!=j['material_id'] or row.get('material_select_type')!='CUSTOM' or row.get('material_status') not in ('DELIVERY_OK','DELIVERY_NOT','EXCLUDE') or row.get('is_delete') is True:raise Blocked('Prior membership changed; do not re-add')
  # Independently reconcile aliases using official material ID + signature.
  self.api.reconcile_detail(ACCOUNT,PLAN,self.detail(j),[j['video_id']])
  return {'request_id':r['request_id'],'material_id':j['material_id'],'video_id':j['video_id'],'retained':True}
 def cover(self,j):
  self.write_guard(j);self.api.before_write=lambda:self.write_guard(j)
  return self.api.cover(self.clip(j),ACCOUNT)
 def append(self,j):
  self.write_guard(j);self.api.before_write=lambda:self.write_guard(j)
  return self.api.append(ACCOUNT,PLAN,j['video_id'],j['cover_id'])
