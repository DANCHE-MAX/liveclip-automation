"""Durable private-link sender sharing the existing delivery and batch locks.

No desktop access. Unknown writes require reconciliation, never blind retry.
"""
import argparse,hashlib,json,os,subprocess
from datetime import datetime,timezone
from pathlib import Path
from .doubao_audio import atomic_json
from .clipping_sop import digest
from .workflow_locks import hold_resources,check_control
from .cloud_delivery import private_for_external_download
from .api_delivery_receipt import verify_message


def now():return datetime.now(timezone.utc).isoformat()
def read(p):return json.loads(Path(p).read_text())

class APIError(RuntimeError):
    def __init__(self,response):
        self.response=response
        super().__init__(json.dumps(response,ensure_ascii=False))

class CLI:
    def __init__(self,root):self.root=Path(root)
    def call(self,args):
        env={**os.environ,'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'}
        p=subprocess.run(['lark-cli',*args,'--as','user','--json'],cwd=self.root,env=env,capture_output=True,text=True,timeout=300)
        result=json.loads(p.stdout or p.stderr)
        if p.returncode or result.get('ok') is not True:raise APIError(result)
        return result
    def write(self,name,args,audit,check):
        path=audit/(name+'.json');intent=audit/(name+'_intent.json')
        signature=hashlib.sha256(json.dumps(args,ensure_ascii=False).encode()).hexdigest()
        if intent.exists():
            if read(intent)['signature']!=signature:raise ValueError('Frozen request changed')
            if path.exists():return read(path)
            raise ValueError('Unknown '+name+' outcome; reconcile before any retry')
        check();atomic_json(intent,{'signature':signature,'at':now(),'args':args})
        try:response=self.call(args)
        except APIError as error:
            atomic_json(audit/(name+'_error.json'),error.response)
            raise
        atomic_json(path,response);return response
    def verify_sender(self,config):
        p=subprocess.run(['lark-cli','auth','status','--json','--verify'],cwd=self.root,capture_output=True,text=True,timeout=45)
        r=json.loads(p.stdout or p.stderr);u=r.get('identities',{}).get('user',{})
        if p.returncode or u.get('verified') is not True or u.get('openId')!=config['sender_open_id']:raise ValueError('Actual sending identity differs')
    def prepare(self,path,config,audit,check):
        self.verify_sender(config)
        target=self.call(['contact','+search-user','--query','邵鹏辉','--has-chatted'])
        matches=[u for u in target['data']['users'] if u.get('open_id')==config['recipient']['open_id'] and u.get('p2p_chat_id')==config['recipient']['chat_id'] and u.get('is_cross_tenant') is True]
        if len(matches)!=1:raise ValueError('Exact external recipient not verified')
        atomic_json(audit/'recipient.json',target)
        imported=audit/'imported_cloud.json'
        if imported.exists():
            cloud=read(imported)
            if cloud['source_sha256']!=digest(path) or cloud['recipient_open_id']!=config['recipient']['open_id']:raise ValueError('Imported probe identity differs')
        else:
            r=self.write('upload',['drive','+upload','--file',str(path.relative_to(self.root))],audit,check)
            cloud=r['data']
            if cloud.get('size')!=path.stat().st_size:raise ValueError('Uploaded size differs')
        token=cloud['file_token'];params=json.dumps({'token':token,'type':'file'})
        desired={'external_access':True,'link_share_entity':'closed','security_entity':'anyone_can_view','share_entity':'only_full_access'}
        if not imported.exists():
            self.write('privacy',['drive','permission.public','patch','--params',params,'--data',json.dumps(desired),'--yes'],audit,check)
            self.write('grant',['drive','+member-add','--token',token,'--type','file','--member-type','openid','--member-id',config['recipient']['open_id'],'--perm','view','--yes'],audit,check)
        else:
            proof=read(cloud['grant_receipt'])
            g=proof.get('data',{})
            if proof.get('ok') is not True or g.get('resource_token')!=token or g.get('member_id')!=config['recipient']['open_id'] or g.get('perm')!='view':raise ValueError('Imported grant not verified')
        settings=self.call(['drive','permission.public','get','--params',params]);atomic_json(audit/'permissions_readback.json',settings)
        if not private_for_external_download(settings['data']['permission_public']):raise ValueError('Private download settings not verified')
        meta=self.call(['drive','metas','batch_query','--data',json.dumps({'request_docs':[{'doc_token':token,'doc_type':'file'}],'with_url':True})]);atomic_json(audit/'metadata.json',meta)
        rows=[m for m in meta['data']['metas'] if m.get('doc_token')==token and m.get('title')==path.name and m.get('owner_id')==config['sender_open_id']]
        if len(rows)!=1 or not rows[0].get('url'):raise ValueError('Cloud file identity not verified')
        return {'file_token':token,'url':rows[0]['url']}
    def send(self,text,config,key,audit,check):
        self.verify_sender(config)
        response=self.write('send',['im','+messages-send','--chat-id',config['recipient']['chat_id'],'--text',text,'--idempotency-key',key],audit,check)
        mid=response.get('data',{}).get('message_id')
        if not mid:raise ValueError('Missing message ID; reconcile')
        return mid
    def read(self,mid,config):
        return self.call(['im','+messages-mget','--message-ids',mid,'--no-reactions'])


def run(root,state_path,client=None):
    root=Path(root).resolve();sp=Path(state_path).resolve(strict=True)
    if not sp.is_relative_to(root/'outputs/reviewed_delivery/batches') or sp.name!='delivery_state.json':raise ValueError('State outside unified queue')
    config=read(root/'config/feishu_api_delivery.json')
    if config.get('enabled') is not True:raise ValueError('API sender disabled')
    if 'allowed_state_paths' in config and str(sp) not in config['allowed_state_paths']:raise ValueError('Batch outside enabled API pilot scope')
    if config.get('identity')!='user' or config.get('transport')!='drive_private_link':raise ValueError('Unsupported identity or transport')
    client=client or CLI(root)
    with hold_resources(root,['delivery'],'feishu_api_delivery',sp):
        state=read(sp)
        if state.get('format_version')!='single_batch_zip_v1':raise ValueError('Single ZIP required')
        a=state['archives']['batch']
        if a['status']=='sent':return state
        path=Path(a['path'])
        if path.is_symlink() or digest(path)!=a['sha256']:raise ValueError('ZIP changed')
        identity={'sha256':a['sha256'],'batch_id':state['batch_id'],'path':str(path),'sender':config['sender_open_id'],'recipient':config['recipient'],'transport':config['transport']}
        api=state.get('api_delivery')
        if api is None:
            if a['status']!='ready' or a.get('send_intent_at') or a.get('send_attempt_count',0):raise ValueError('Existing GUI intent requires reconciliation')
            api={'identity':identity,'stage':'preparing','claimed_at':now()};state['api_delivery']=api
            a.update(status='api_processing',delivery_channel='lark_api');state['status']='api_processing';atomic_json(sp,state)
        elif api['identity']!=identity:raise ValueError('Frozen API identity changed')
        audit=sp.parent/'api';audit.mkdir(exist_ok=True)
        def check():
            check_control(root)
            if read(root/'config/feishu_api_delivery.json')!=config:raise ValueError('Config changed during execution')
            if digest(path)!=a['sha256']:raise ValueError('ZIP changed')
        if api['stage']=='preparing':
            check();cloud=client.prepare(path,config,audit,check)
            api.update(stage='prepared',cloud=cloud,text=f'剪辑批次：{path.name}\n下载链接：{cloud["url"]}\n仅指定收件人可访问。')
            if state.get('test_only'):api['text']='【自动发送联通测试】以下为非业务测试文件，无需处理。\n'+api['text']
            atomic_json(sp,state)
        if api['stage']=='prepared':
            check();api.update(stage='sending',send_started_at=now());a.update(send_attempt_count=1,send_intent_at=api['send_started_at']);atomic_json(sp,state)
            key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()[:40]
            mid=client.send(api['text'],config,key,audit,check)
            api.update(stage='readback',message_id=mid);atomic_json(sp,state)
        if api['stage']=='sending':
            # A crash after saving the complete response can be reconciled locally.
            receipt=audit/'send.json'
            if not receipt.exists():raise ValueError('Unknown send; no automatic resubmission')
            response=read(receipt);mid=response.get('data',{}).get('message_id')
            if response.get('ok') is not True or not mid:raise ValueError('Unknown send response')
            api.update(stage='readback',message_id=mid);atomic_json(sp,state)
        if api['stage']=='readback':
            check();response=client.read(api['message_id'],config);atomic_json(audit/'message_readback.json',response)
            proof=verify_message(response,api['message_id'],config['recipient']['chat_id'],config['sender_open_id'],text=api['text'])
            api.update(stage='complete',verified_at=now());a.update(status='sent',sent_at=api['send_started_at'],readback={**proof,'channel':'lark_api','verified_at':api['verified_at'],'evidence_path':str(audit/'message_readback.json'),'delivery_kind':'private_download_link'})
            state['status']='sent_post_upload_pending';state['cleanup']={'status':'cleanup_pending','sender_cleanup_authorized':False};atomic_json(sp,state)
        from .delivery_recovery import plan
        atomic_json(root/'outputs/reviewed_delivery/resume_state.json',{'updated_at':now(),'delivery_actions':plan(root)})
        return state


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument('--state',type=Path,required=True)
    args=p.parse_args()
    result=run(args.root,args.state);print(json.dumps({'status':result['status'],'api_delivery':result.get('api_delivery')},ensure_ascii=False))
if __name__=='__main__':main()
