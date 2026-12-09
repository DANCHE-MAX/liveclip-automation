#!/usr/bin/env python3
"""Upload reviewed future clips, then enforce tag and running-plan readback."""
import hashlib, importlib.util, json, os, pathlib, sqlite3, sys, time, urllib.error, urllib.parse, urllib.request, uuid
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from liveclip.plain_upload import PlainQueue, RateLimited
from liveclip.qianchuan_auth import load_service, verified_token
from liveclip.api_pacing import RequestPacer
PACING=RequestPacer()
ROOT=pathlib.Path(__file__).resolve().parents[1]
ACCOUNTS=('1799551556946955','1795124141125659')
OUT=ROOT/'data/library_upload'
OUT.mkdir(parents=True,exist_ok=True)
q=PlainQueue(OUT/'queue.sqlite3')

def log(event, **fields):
 record={'time':time.strftime('%Y-%m-%d %H:%M:%S %z'),'event':event,**fields}
 with (OUT/'audit.jsonl').open('a') as f:
  f.write(json.dumps(record,ensure_ascii=False)+'\n');f.flush();os.fsync(f.fileno())
 print(json.dumps(record,ensure_ascii=False),flush=True)

def http_json(req,timeout=25):
 try:
  with PACING.request() as slot:
   slot.describe(req.get_method(),urllib.parse.urlsplit(req.full_url).path,'clip_upload')
   with urllib.request.urlopen(req,timeout=timeout) as response:result=json.load(response)
   slot.result(result)
   return result
 except urllib.error.HTTPError as e:
  if e.code==429:raise RateLimited()
  raise RuntimeError('http_'+str(e.code)) from None

def main():
 if len(sys.argv)!=2:raise RuntimeError('review_report_required')
 from liveclip.material_worker import config,enqueue_report
 if config(ROOT).get('enabled'):
  keys=enqueue_report(ROOT,sys.argv[1]);log('delegated_to_material_worker',jobs=keys);return 0
 control=json.loads((ROOT/'outputs/control_state.json').read_text())
 if control.get('workflow_hold') or control.get('status')=='paused_by_user':raise RuntimeError('workflow_held_or_paused')
 from liveclip.post_upload import check_cooldown
 check_cooldown(control)
 exclusions=set()
 if control.get('post_upload_exclusions'):
  exclusions={x['sha256'] for x in json.loads(pathlib.Path(control['post_upload_exclusions']).read_text())['exclusions']}
 report=json.loads(pathlib.Path(sys.argv[1]).read_text())
 from liveclip.post_upload import excluded_report_indices
 if report.get('accepted') and len(excluded_report_indices(sys.argv[1],q.path,exclusions))==len(report['accepted']):
  log('manual_batch_excluded',writes=0);return 0
 module=load_service()
 # Port 8080 now belongs to the separate workbench-label OAuth app. Probe the
 # actual Qianchuan credential and each destination before any upload instead.
 token=verified_token(module,ACCOUNTS)
 for history in (ROOT/'outputs/qianchuan_untagged_20261120/queue.sqlite3',ROOT/'outputs/qianchuan_first_two_untagged_20261120/queue.sqlite3'):
  q.import_history(history)
 q.import_verified_audit(ROOT/'outputs/qianchuan_upload_20261119/audit.jsonl',ROOT/'outputs/deepseek_manualaligned_retry_20261119/clips')
 q.stage_report(sys.argv[1],ACCOUNTS,excluded_hashes=exclusions)
 expected={}
 def signature(row):return hashlib.md5(pathlib.Path(row['path']).read_bytes()).hexdigest()
 def find(row):
  sig=signature(row);query=urllib.parse.urlencode({'advertiser_id':row['account'],'filtering':json.dumps({'signatures':[sig]},separators=(',',':')),'page':1,'page_size':100})
  res=http_json(urllib.request.Request('https://api.oceanengine.com/open_api/v1.0/qianchuan/video/get/?'+query,headers={'Access-Token':token}))
  code=res.get('code')
  if code in (40100,429):raise RateLimited()
  if code!=0:raise RuntimeError('readback_code_'+str(code))
  data=res.get('data') or {};items=data.get('list')
  if not isinstance(items,list) or (data.get('page_info') or {}).get('total_page',1)>1:raise RuntimeError('invalid_readback')
  return [x for x in items if x.get('signature')==sig]
 def lookup(row):
  found=find(row)
  if found:log('existing',account=row['account'],file=pathlib.Path(row['path']).name,video_ids=[str(x.get('id')) for x in found])
  if not found:return False
  if len(found)!=1 or not found[0].get('id'):raise RuntimeError('existing_video_identity_ambiguous')
  return {'video_id':str(found[0]['id'])}
 def upload(row):
  path=pathlib.Path(row['path']);sig=signature(row);boundary='----Liveclip'+uuid.uuid4().hex
  upload_filename='直播切片_'+row['sha256'][:16]+'.mp4'
  fields={'advertiser_id':row['account'],'upload_type':'UPLOAD_BY_FILE','video_signature':sig,'filename':upload_filename};body=bytearray()
  for k,v in fields.items():body.extend(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+k+'"\r\n\r\n'+v+'\r\n').encode())
  body.extend(('--'+boundary+'\r\nContent-Disposition: form-data; name="video_file"; filename="'+path.name+'"\r\nContent-Type: video/mp4\r\n\r\n').encode());body.extend(path.read_bytes());body.extend(('\r\n--'+boundary+'--\r\n').encode())
  log('upload_started',account=row['account'],file=path.name,sha256=row['sha256'],upload_filename=upload_filename)
  req=urllib.request.Request('https://ad.oceanengine.com/open_api/2/file/video/ad/',data=bytes(body),headers={'Access-Token':token,'Content-Type':'multipart/form-data; boundary='+boundary},method='POST')
  try:res=http_json(req,timeout=90)
  except RateLimited:
   log('upload_rate_limited',account=row['account'],file=path.name)
   return {'code':429}
  data=res.get('data') or {};vid=data.get('video_id');code=res.get('code')
  if vid:expected[row['id']]=str(vid)
  log('upload_response',account=row['account'],file=path.name,code=code,message=res.get('message'),video_id=vid,material_id=data.get('material_id'),request_id=res.get('request_id'))
  return {'code':code,'video_id':str(vid) if vid else None}
 def verify(row):
  target=expected.get(row['id'])
  if not target:return None
  for i in range(7):
   found=find(row)
   if any(str(x.get('id'))==target for x in found):
    log('verified',account=row['account'],file=pathlib.Path(row['path']).name,video_id=target)
    return True
   if i<6:time.sleep(5)
  log('readback_pending',account=row['account'],file=pathlib.Path(row['path']).name,video_id=target)
  return None
 current_hashes={c['sha256'] for c in report['accepted'] if c['sha256'] not in exclusions}
 result=q.run(lookup,upload,verify,only_hashes=current_hashes,only_accounts=ACCOUNTS)
 log('queue_stopped',result=result,rows=[{'account':r['account'],'file':pathlib.Path(r['path']).name,'status':r['status'],'video_id':r['video_id'],'code':r['code']} for r in q.rows()])
 if result=='complete' and control.get('post_upload_requirements')=='tag_and_running_plans_v1':
  from liveclip.post_upload import PostUpload,OfficialAdapter,load_report_clips
  clips=load_report_clips(sys.argv[1],q.path,exclusions)
  post=PostUpload(ROOT/'data/post_upload/state.json',exclusions=exclusions).process(clips,OfficialAdapter(token))
  log('post_upload_stopped',status=post['status'],clip_count=len(clips))
 return 0 if result=='complete' else 2
if __name__=='__main__':
 try:sys.exit(main())
 except Exception as e:
  from liveclip.post_upload import tag_handoff_result
  handoff=tag_handoff_result(e)
  if handoff:
   log('post_upload_tag_handoff',**handoff)
   sys.exit(3)
  log('fatal',error_type=type(e).__name__,detail=str(e) if isinstance(e,RuntimeError) else 'see local checks')
  sys.exit(2)
