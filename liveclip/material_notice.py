"""One frozen group notification after all upload/tag official proofs are complete."""
import hashlib,json
from pathlib import Path
from .doubao_audio import atomic_json

def tick(folder,spec,get,send):
 folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
 identity=hashlib.sha256(json.dumps(spec,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
 frozen=folder/'spec.json'
 if frozen.exists() and json.loads(frozen.read_text())!=spec:raise ValueError('Frozen notification specification changed')
 if not frozen.exists():atomic_json(frozen,spec)
 final=folder/'complete.json'
 if final.exists():return json.loads(final.read_text())
 keys=spec['keys']
 if not keys or len(set(keys))!=len(keys):raise ValueError('Notice item identities invalid')
 proofs=[]
 for key in keys:
  j=get(key)
  if not j or j.get('status') not in ('complete','tag_complete'):return {'status':'waiting','total':len(keys)}
  if j.get('account')!=spec['account']:raise ValueError('Notice account changed')
  tag=j.get('tag_readback')
  if not tag and key in spec.get('imported_tag_proofs',{}):tag=json.loads(Path(spec['imported_tag_proofs'][key]).read_text())
  if not tag or tag.get('status')!='confirmed':raise ValueError('Completed item lacks official tag proof')
  r=tag.get('readback') or {}
  if not r.get('request_id') or '切片' not in (r.get('tags') or []) or any(str(r.get(k))!=str(j.get(k)) for k in ('sha256','account','video_id','material_id')):raise ValueError('Official tag proof identity incomplete')
  proofs.append({'key':key,'request_id':r['request_id']})
 text=f'【批次 {spec["batch_id"]}】切片已完成素材追投，共{len(keys)}条，有{len(proofs)}条完成打标。\n账号：LJ。\n本次执行范围为素材库上传与“切片”打标，未执行新的计划追加。'
 atomic_json(folder/'ready.json',{'text':text,'proofs':proofs,'spec_sha256':identity})
 mid=send('material-tags-'+identity,text)
 value={'status':'sent_verified','message_id':mid,'batch_id':spec['batch_id'],'text':text,'proofs':proofs};atomic_json(final,value);return value
