"""Explicit bot/group cloud delivery. Durable block receipts; unknown writes stop.
No scheduler, desktop, credentials export, remote deletion, or old-channel adoption.
Optional local ZIP cleanup uses the separately authorized group cleanup policy.
"""
import argparse,hashlib,json,math,os,subprocess,tempfile,zipfile,zlib
from pathlib import Path
from .doubao_audio import atomic_json
from .workflow_locks import hold_resources,check_control
from .api_delivery_receipt import verify_message

def sha256(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
 return h.hexdigest()
def read(path):return json.loads(Path(path).read_text())
class ReconciliationRequired(RuntimeError):pass
class CLIError(RuntimeError):
 def __init__(self,response):self.response=response;super().__init__(json.dumps(response,ensure_ascii=False))

class Journal:
 def __init__(self,path):self.path=Path(path);self.path.mkdir(parents=True,exist_ok=True)
 def once(self,name,identity,operation,check):
  intent=self.path/(name+'_intent.json');receipt=self.path/(name+'.json')
  if intent.exists():
   if read(intent)!=identity:raise ValueError('Frozen request identity changed: '+name)
   if receipt.exists():return read(receipt)
   raise ReconciliationRequired('Unknown '+name+' outcome; reconcile before retry')
  check();atomic_json(intent,identity)
  try:result=operation()
  except CLIError as e:atomic_json(self.path/(name+'_error.json'),e.response);raise
  atomic_json(receipt,result);return result

def upload_blocks(path,journal,adapter,check):
 path=Path(path);identity={'path':str(path.resolve()),'sha256':sha256(path),'size':path.stat().st_size}
 frozen=journal.path/'source.json'
 if frozen.exists() and read(frozen)!=identity:raise ValueError('Upload source changed')
 atomic_json(frozen,identity)
 prepared=journal.once('prepare',identity,lambda:adapter.prepare(path),check)
 uid=prepared['upload_id'];size=prepared['block_size'];count=prepared['block_num']
 if type(size)!=int or size<=0 or type(count)!=int or count!=math.ceil(identity['size']/size):raise ValueError('Invalid remote block plan')
 with path.open('rb') as f:
  for seq in range(count):
   block=f.read(size);key={'upload_id':uid,'seq':seq,'size':len(block),'sha256':hashlib.sha256(block).hexdigest()}
   journal.once(f'part_{seq:06d}',key,lambda seq=seq,block=block:adapter.part(uid,seq,block),check)
   atomic_json(journal.path/'progress.json',{'status':'uploading','completed_blocks':seq+1,'block_count':count,'upload_id':uid})
 if sha256(path)!=identity['sha256']:raise ValueError('Source mutated during upload')
 result=journal.once('finish',{'upload_id':uid,'block_num':count},lambda:adapter.finish(uid,count),check)
 if not result.get('file_token'):raise ValueError('No finished file token')
 atomic_json(journal.path/'progress.json',{'status':'uploaded','completed_blocks':count,'block_count':count,'file_token':result['file_token']})
 return result

def build_topic_zip(destination,source,clips,topic):
 destination=Path(destination);source=Path(source);destination.parent.mkdir(parents=True,exist_ok=True)
 from .media_lifecycle import enabled,prepare_package
 project=Path(__file__).resolve().parents[1]
 if destination.resolve().is_relative_to(project) and enabled(project):
  destination,source,clips=prepare_package(project,destination.resolve(),source.resolve(),clips)
 def safe(s):
  if not isinstance(s,str) or not s or '/' in s or '\\' in s or s in ('.','..'):raise ValueError('Unsafe archive name')
  return s
 safe(topic);safe(source.name)
 if not clips or len({c['sha256'] for c in clips})!=len(clips):raise ValueError('Empty or duplicate clips')
 entries=[('原片/'+source.name,source,sha256(source))]
 for c in clips:
  if sha256(c['path'])!=c['sha256']:raise ValueError('Clip hash mismatch')
  entries.append((f'切片/{c["id"]:02d}_{safe(c["title"])}.mp4',Path(c['path']),c['sha256']))
 manifest={'topic':topic,'clip_count':len(clips),'source_sha256':entries[0][2],'files':[{'name':n,'sha256':h,'size':p.stat().st_size} for n,p,h in entries],'clips':[{k:v for k,v in c.items() if k!='path'} for c in clips]}
 if not destination.exists():
  temporary=destination.with_suffix('.zip.tmp')
  with zipfile.ZipFile(temporary,'w',zipfile.ZIP_STORED,allowZip64=True) as z:
   for name,path,_ in entries:z.write(path,name)
   z.writestr('交付清单.json',json.dumps(manifest,ensure_ascii=False,indent=2))
  temporary.replace(destination)
 with zipfile.ZipFile(destination) as z:
  if json.loads(z.read('交付清单.json'))!=manifest:raise ValueError('Existing archive identity differs')
  if set(z.namelist())!={n for n,_,_ in entries}|{'交付清单.json'}:raise ValueError('Unexpected ZIP entries')
  if z.testzip() is not None:raise ValueError('ZIP CRC failure')
  for name,_,digest in entries:
   h=hashlib.sha256()
   with z.open(name) as f:
    for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
   if h.hexdigest()!=digest:raise ValueError('ZIP byte identity mismatch')
 return {'path':str(destination.resolve()),'sha256':sha256(destination),'size':destination.stat().st_size,'clip_count':len(clips),'topic':topic,'source_sha256':manifest['source_sha256']}

def verify_group_access(settings,members,chat):
 desired={'link_share_entity':'closed','external_access':False,'security_entity':'anyone_can_view','share_entity':'only_full_access'}
 if any(settings.get(k)!=v for k,v in desired.items()):raise ValueError('Private group download settings not verified')
 if not any(m.get('member_type')=='openchat' and m.get('member_id')==chat and m.get('perm') in ('view','edit','full_access') for m in members):raise ValueError('Group permission readback missing')

class BotCLI:
 def __init__(self,root,config):self.root=Path(root);self.config=config
 def call(self,args):
  env={**os.environ,'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'}
  p=subprocess.run(['lark-cli','--profile',self.config['profile'],*args,'--as','bot','--json'],cwd=self.root,env=env,capture_output=True,text=True,timeout=300)
  for text in (p.stdout,p.stderr):
   try:r=json.loads(text);break
   except ValueError:continue
  else:raise ReconciliationRequired('CLI returned no JSON; do not repeat writes')
  if p.returncode or r.get('ok') is not True:raise CLIError(r)
  return r['data']
 def api(self,method,path,body=None,params=None,file=None):
  args=['api',method,path]
  if body is not None:args+=['--data',json.dumps(body)]
  if params is not None:args+=['--params',json.dumps(params)]
  if file:args+=['--file','file='+str(Path(file).relative_to(self.root))]
  return self.call(args)
 def preflight(self):
  # Independent message readback pins actual sender profile, not merely a config label.
  prior=self.call(['im','+messages-mget','--message-ids',self.config['identity_probe_message'],'--no-reactions'])
  rows=prior['messages']
  if len(rows)!=1 or rows[0]['sender']['id']!=self.config['app_id'] or rows[0]['chat_id']!=self.config['chat_id']:raise ValueError('Bot identity differs')
  chat=self.call(['im','chats','get','--params',json.dumps({'chat_id':self.config['chat_id']})])
  if chat['name']!=self.config['group_name'] or chat.get('external') is not False:raise ValueError('Target group changed')
  members=self.call(['im','+chat-members-list','--chat-id',self.config['chat_id'],'--page-all'])
  if members.get('has_more') or members.get('truncations'):raise ValueError('Incomplete group membership')
  if not any(m['member_id']==self.config['recipient_open_id'] for m in members['users']):raise ValueError('Intended recipient missing')
  drive=self.call(['drive','files','list'])
  return {'chat':chat,'members':members,'drive':drive}
 def prepare(self,path):return self.api('POST','/open-apis/drive/v1/files/upload_prepare',{'file_name':path.name,'parent_type':'explorer','parent_node':self.config.get('folder_token',''),'size':path.stat().st_size})
 def part(self,uid,seq,data):
  cache=self.root/'data/large_cloud_delivery_parts';cache.mkdir(parents=True,exist_ok=True)
  fd,name=tempfile.mkstemp(dir=cache,suffix='.part')
  try:
   with os.fdopen(fd,'wb') as f:f.write(data)
   return self.api('POST','/open-apis/drive/v1/files/upload_part',{'upload_id':uid,'seq':seq,'size':len(data),'checksum':str(zlib.adler32(data)&0xffffffff)},file=name)
  finally:Path(name).unlink(missing_ok=True)
 def finish(self,uid,count):return self.api('POST','/open-apis/drive/v1/files/upload_finish',{'upload_id':uid,'block_num':count})
 def permissions(self,token):
  settings=self.call(['drive','permission.public','get','--params',json.dumps({'token':token,'type':'file'})])['permission_public']
  members=self.api('GET',f'/open-apis/drive/v1/permissions/{token}/members',params={'type':'file'})
  if members.get('has_more'):raise ValueError('Permission list incomplete')
  return settings,members.get('members',members.get('items',[]))

def deliver(root,config_path,manifest_path):
 root=Path(root).resolve();config_path=Path(config_path).resolve();manifest_path=Path(manifest_path).resolve();config=read(config_path);manifest=read(manifest_path)
 if manifest_path!=root/config['allowed_manifest']:raise ValueError('Manifest outside authorized pilot')
 if config.get('enabled') is not True:raise ValueError('Cloud delivery disabled')
 from .batch_delivery import batch_mode,require_finished
 if batch_mode(root):
  state_path=root/'data/clip_progress/state.json'
  state=read(state_path) if state_path.exists() else {'batches':[]}
  batches=[b for b in state['batches'] if any(x['sha']==manifest.get('source_sha256') for x in b['sources'])]
  if batches:
   if len(batches)!=1:raise ValueError('Ambiguous delivery batch')
   require_finished(root,batches[0])
 out=manifest_path.parent;adapter=BotCLI(root,config)
 with hold_resources(root,['delivery'],'large_cloud_delivery'):
  def check():
   check_control(root)
   if read(config_path)!=config or read(manifest_path)!=manifest:raise ValueError('Frozen configuration changed')
  check()
  staged=out/'media_staged.json'
  if staged.exists() and read(staged).get('status')=='staged':
   for index,package in enumerate(manifest['packages'],1):
    if read(out/f'cloud_{index:02d}'/'delivery_identity.json')!={'config':config,'package':package}:raise ValueError('Staged identity changed')
   return read(out/'delivery_result.json')['packages']
  try:preflight=adapter.preflight()
  except CLIError as e:atomic_json(out/'blocked.json',{'status':'blocked_preflight','sent':False,'error':e.response});raise
  atomic_json(out/'preflight.json',preflight);proofs=[]
  for index,package in enumerate(manifest['packages'],1):
   path=Path(package['path']);check()
   cleanup_receipt=out/f'cloud_{index:02d}'/'cleanup_receipt.json'
   if cleanup_receipt.exists():
    prior=read(cleanup_receipt)
    pin=read(cleanup_receipt.parent/'delivery_identity.json')
    if pin!={'config':config,'package':package}:raise ValueError('Cleaned delivery identity changed')
    if prior.get('status')=='complete':
     proofs.append(prior['message']);continue
    if prior.get('status')=='in_progress':
     raise ReconciliationRequired('Local cleanup interrupted; resume cloud_cleanup, never resend')
   if sha256(path)!=package['sha256']:raise ValueError('Package changed')
   journal=Journal(out/f'cloud_{index:02d}');frozen={'config':config,'package':package};pin=journal.path/'delivery_identity.json'
   if pin.exists() and read(pin)!=frozen:raise ValueError('Delivery identity changed')
   atomic_json(pin,frozen)
   cloud=upload_blocks(path,journal,adapter,check);token=cloud['file_token'];params=json.dumps({'token':token,'type':'file'})
   settings={'external_access':False,'link_share_entity':'closed','security_entity':'anyone_can_view','share_entity':'only_full_access'}
   journal.once('privacy',{'token':token,**settings},lambda:adapter.call(['drive','permission.public','patch','--params',params,'--data',json.dumps(settings),'--yes']),check)
   journal.once('grant',{'token':token,'chat_id':config['chat_id'],'perm':'view'},lambda:adapter.call(['drive','+member-add','--token',token,'--type','file','--member-type','openchat','--member-id',config['chat_id'],'--perm','view','--yes']),check)
   public,members=adapter.permissions(token);verify_group_access(public,members,config['chat_id']);atomic_json(journal.path/'permission_readback.json',{'settings':public,'members':members})
   # Download as owner bot for actual byte verification; this does NOT claim recipient download.
   downloaded=journal.path/'download_verified.zip'
   if not downloaded.exists() or sha256(downloaded)!=package['sha256']:
    check();temporary=downloaded.with_suffix('.download.tmp')
    adapter.call(['drive','+download','--file-token',token,'--output',str(temporary.relative_to(root)),'--overwrite'])
    if sha256(temporary)!=package['sha256']:raise ValueError('Remote download hash mismatch')
    temporary.replace(downloaded)
   atomic_json(journal.path/'download_verification.json',{'token':token,'sha256':package['sha256'],'owner_bot_bytes_verified':True,'recipient_download_verified':False})
   meta=adapter.call(['drive','metas','batch_query','--data',json.dumps({'request_docs':[{'doc_token':token,'doc_type':'file'}],'with_url':True})]);matches=[x for x in meta['metas'] if x.get('doc_token')==token and x.get('title')==path.name and x.get('url')]
   if len(matches)!=1:raise ValueError('Remote metadata mismatch')
   atomic_json(journal.path/'metadata.json',meta);url=matches[0]['url']
   text=f'商品讲解切片｜{package["topic"]}\n{path.name}\n内含完整原片1条、切片{package["clip_count"]}条及清单。\n下载：{url}\n已授权本群阅读和下载。'
   key=hashlib.sha256((config['chat_id']+package['sha256']+'cloud').encode()).hexdigest()[:40]
   sent=journal.once('send',{'chat_id':config['chat_id'],'text':text,'key':key},lambda:adapter.call(['im','+messages-send','--chat-id',config['chat_id'],'--text',text,'--idempotency-key',key]),check)
   message=adapter.call(['im','+messages-mget','--message-ids',sent['message_id'],'--no-reactions']);atomic_json(journal.path/'message_readback.json',message)
   proof=verify_message({'ok':True,'data':message},sent['message_id'],config['chat_id'],config['app_id'],text=text)
   proof.update(topic=package['topic'],url=url,remote_bytes_verified=True,recipient_download_verified=False);proofs.append(proof)
   atomic_json(out/'delivery_result.json',{'status':'complete' if len(proofs)==len(manifest['packages']) else 'partial','packages':proofs})
  from .media_lifecycle import enabled,stage
  if enabled(root):
   # Historical deliveries keep their frozen paths and existing receipts.
   if not all(Path(p['path']).is_relative_to(root/'自动化切片/待发送ZIP') for p in manifest['packages']):return proofs
   stage(root,out,[Path(p['path']) for p in manifest['packages']],verified=True,extra_files=[out/f'cloud_{i:02d}'/'download_verified.zip' for i in range(1,len(manifest['packages'])+1)])
   return proofs
  policy_path=root/'config/group_cleanup.json'
  if policy_path.exists() and read(policy_path).get('enabled') is True:
   from .cloud_cleanup import cleanup_package
   policy=read(policy_path)
   if any(policy.get(k)!=config.get(k) for k in ('chat_id','app_id')):raise ValueError('Cleanup group differs')
   for index,_ in enumerate(manifest['packages'],1):
    check();cleanup_package(root,out/f'cloud_{index:02d}',config,adapter,apply=True)
  return proofs

def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);parser.add_argument('--config',type=Path,required=True);parser.add_argument('--manifest',type=Path,required=True)
 args=parser.parse_args();print(json.dumps(deliver(args.root,args.config,args.manifest),ensure_ascii=False))
if __name__=='__main__':main()
