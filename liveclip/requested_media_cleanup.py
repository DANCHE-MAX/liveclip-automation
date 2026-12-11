"""Read-only completion and exact-file guards for explicitly requested cleanup.

No API calls, deletion, queue changes, or source/approval mutations happen here.
"""
from pathlib import Path
import re,json
from .clipping_sop import digest
from .material_worker import ACCOUNT,PLAN

def _request_id(value):
 return isinstance(value.get('request_id'),str) and bool(value['request_id'])

def verify_completion(request,jobs,library,plan):
 if not request.get('authorization') or (request.get('account'),request.get('plan'))!=(ACCOUNT,PLAN):raise ValueError('Missing explicit cleanup scope')
 items=request.get('items',[]);keys=[x['key'] for x in items]
 if request.get('cleanup_requires_all_12_upload_tag_plan_and_zip_verified') is True and len(keys)!=12:raise ValueError('This authorization requires all twelve exact clips')
 if not keys or len(set(keys))!=len(keys) or {j['key'] for j in jobs}!=set(keys) or len(jobs)!=len(keys):raise ValueError('Cleanup job set differs')
 if type(library.get('code')) is not int or library['code']!=0 or not _request_id(library):raise ValueError('Fresh official library readback required')
 data=library.get('data',{});rows=data.get('list');page=data.get('page_info',{})
 if not isinstance(rows,list) or page.get('page')!=1 or page.get('total_page')!=1 or page.get('total_number',page.get('total_num'))!=len(rows) or len(rows)!=len(keys):raise ValueError('Fresh library coverage incomplete')
 if str(plan.get('ad_id'))!=PLAN or not _request_id(plan) or not isinstance(plan.get('ids'),list):raise ValueError('Fresh target-plan proof required')
 if not all(isinstance(v,str) and v for v in plan['ids']) or len(set(plan['ids']))!=len(plan['ids']):raise ValueError('Plan material identities malformed')
 bykey={j['key']:j for j in jobs};expected=set()
 for item in items:
  j=bykey[item['key']];sha=item['clip']['sha256'];expected.add(sha)
  if not isinstance(sha,str) or not re.fullmatch('[a-f0-9]{64}',sha) or not isinstance(j.get('md5'),str) or not re.fullmatch('[a-f0-9]{32}',j['md5']) or not isinstance(j.get('video_id'),str) or not j['video_id'] or not re.fullmatch('[0-9]+',str(j.get('material_id',''))):raise ValueError('Nonempty verified material identities required')
  if j['key']!=ACCOUNT+':'+PLAN+':'+sha or (j.get('account'),j.get('plan'),j.get('sha256'),j.get('status'))!=(ACCOUNT,PLAN,sha,'complete'):raise ValueError('Requested upload/tag/append is not complete')
  upload=j.get('upload_readback',{});tag=j.get('tag_readback',{});tag_read=tag.get('readback',{})
  if not _request_id(upload) or upload.get('id')!=j.get('video_id') or upload.get('signature')!=j.get('md5') or str(upload.get('material_id'))!=str(j.get('material_id')):raise ValueError('Official upload identity missing')
  if tag.get('status')!='confirmed' or not _request_id(tag_read) or not isinstance(tag_read.get('tags'),list) or not all(isinstance(v,str) for v in tag_read['tags']) or '切片' not in tag_read['tags']:raise ValueError('Official tag confirmation missing')
  if not _request_id(j.get('plan_readback',{})):raise ValueError('Append readback missing')
  matches=[x for x in rows if x.get('signature')==j['md5']]
  if len(matches)!=1:raise ValueError('Fresh material signature ambiguous')
  fresh=matches[0]
  if fresh.get('id')!=j['video_id'] or str(fresh.get('material_id'))!=str(j['material_id']) or not isinstance(fresh.get('tags'),list) or not all(isinstance(v,str) for v in fresh['tags']) or '切片' not in fresh['tags']:raise ValueError('Fresh upload/tag identity differs')
  if not set(tag.get('before_tags',[])).issubset(fresh['tags']):raise ValueError('Previous material tags missing')
  if j['video_id'] not in plan['ids'] or not set(j.get('before_ids',[])).issubset(plan['ids']):raise ValueError('Fresh plan membership or previous members missing')
 if len(expected)!=len(items) or {x.get('signature') for x in rows}!={j['md5'] for j in jobs}:raise ValueError('Fresh material set differs')
 return expected

def verify_files(root,files,allowed_sha256,original_sha256):
 root=Path(root).resolve()
 if set(allowed_sha256)&set(original_sha256):raise ValueError('Originals must never be cleanup candidates')
 seen=set()
 for item in files:
  path=Path(item['path'])
  if not path.is_absolute() or not path.is_relative_to(root) or path.resolve()!=path or path in seen or path.suffix not in ('.mp4','.zip') or any(x.is_symlink() for x in (path,*path.parents)):raise ValueError('Unsafe or duplicate cleanup path')
  seen.add(path)
  if item['sha256'] not in allowed_sha256 or item['sha256'] in original_sha256 or not path.is_file() or path.stat().st_size!=item['bytes'] or digest(path)!=item['sha256']:raise ValueError('Cleanup media identity differs')
 return files

def historical_cleanup(root,sha):
 """Exact completed local cleanup evidence, for status only, never admission."""
 root=Path(root).resolve();matches=[]
 def read(p):return json.loads(Path(p).read_text())
 def safe(p):
  p=Path(p)
  if not p.is_absolute() or not p.is_relative_to(root) or p.resolve()!=p or any(x.is_symlink() for x in (p,*p.parents)):raise ValueError('Unsafe cleanup audit')
  return p
 for p in (root/'outputs').glob('completed_upload_cache_cleanup_*/cleanup_receipt.json'):
  v=read(safe(p))
  if v.get('version')!='requested_dual_cleanup_v1' or not any(x.get('clip_sha256')==sha for x in v.get('results',[])):continue
  if v.get('status')!='complete':continue
  if v.get('method')!='permanent_delete' or not v.get('authorization') or v.get('queue_rows_modified') is not False or v.get('logs_or_receipts_deleted') is not False:raise ValueError('Incomplete historical cleanup authorization')
  for name,expected in v['pins'].items():
   if digest(safe(name))!=expected:raise ValueError('Historical cleanup evidence changed')
  inputs=v['inputs']
  if any(name not in v['pins'] for name in inputs.values()):raise ValueError('Historical cleanup input unpinned')
  request=read(inputs['request']);jobs=read(inputs['queue']);library=read(inputs['library']);plan=read(inputs['plan'])
  expected=verify_completion(request,jobs,library,plan);delivery=read(inputs['delivery'])
  if delivery.get('status')!='verified' or {x.get('clip_sha256') for x in delivery.get('items',[])}!=expected or len(delivery['items'])!=len(expected):raise ValueError('Historical ZIP coverage incomplete')
  for x in delivery['items']:
   if not x.get('message_id') or not x.get('file_token') or not x.get('package_sha256') or any(x.get(k) is not True for k in ('remote_bytes_verified','group_access_verified','message_exists')):raise ValueError('Historical ZIP confirmation incomplete')
  files=v.get('files',[])
  if not files or len({x['path'] for x in files})!=len(files):raise ValueError('Historical cleanup file set invalid')
  for x in files:
   if x.get('status')!='deleted' or x.get('original_path_absent') is not True or safe(x['path']).exists():raise ValueError('Historical media deletion incomplete or recreated')
  matches.append((v,request,delivery))
 if len(matches)>1:raise ValueError('Ambiguous historical cleanup')
 return matches[0] if matches else None

def historical_result(root,result):
 if Path(result.get('video','')).exists():return None
 checked=historical_cleanup(root,result.get('sha256'))
 if not checked:return None
 receipt,request,_=checked;rows=[x for x in receipt['results'] if x['clip_sha256']==result['sha256']]
 if len(rows)!=1:raise ValueError('Historical accepted result is ambiguous')
 row=rows[0];path=Path(row['path'])
 if receipt['pins'].get(str(path))!=row['sha256'] or digest(path)!=row['sha256'] or json.loads(path.read_text())!=result or result.get('status')!='accepted':raise ValueError('Historical result differs from accepted evidence')
 if not any(x['path']==result['video'] and x['sha256']==result['sha256'] for x in receipt['files']):raise ValueError('Missing candidate is not this cleanup')
 return {'status':'delivered_cleaned','live_media_available':False}

def historical_delivery(root,job,sha,recipient):
 checked=historical_cleanup(root,sha)
 if not checked:return None
 _,request,delivery=checked
 if not any(x['job']==job and x['clip']['sha256']==sha for x in request['items']):raise ValueError('Historical delivery job differs')
 rows=[x for x in delivery['items'] if x['clip_sha256']==sha]
 if len(rows)!=1 or rows[0].get('chat_id')!=recipient.get('chat_id') or rows[0].get('sender_id')!=recipient.get('app_id'):raise ValueError('Historical delivery recipient differs')
 return rows
