"""Read-only API checks. Never uploads, grants access or sends messages."""
import json,os,subprocess,sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from liveclip.doubao_audio import atomic_json
config=json.loads((root/'config/feishu_api_delivery.json').read_text())
out=root/'outputs/feishu_api_pilot_20261204';out.mkdir(exist_ok=True)
def call(name,args):
 env={**os.environ,'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'}
 p=subprocess.run(['lark-cli',*args],cwd=root,env=env,capture_output=True,text=True,timeout=90)
 try:r=json.loads(p.stdout or p.stderr)
 except ValueError:r={'ok':False,'error':'unparseable response','exit_code':p.returncode}
 atomic_json(out/(name+'.json'),r)
 return r
identity=call('auth',['auth','status','--json','--verify'])
u=identity.get('identities',{}).get('user',{})
if u.get('verified') is not True or u.get('openId')!=config['sender_open_id']:raise SystemExit('BLOCKED: sender identity')
r=call('recipient',['contact','+search-user','--query',config['recipient']['name'],'--has-chatted','--as','user','--json'])
matches=[x for x in r.get('data',{}).get('users',[]) if x.get('open_id')==config['recipient']['open_id'] and x.get('is_cross_tenant') is True and x.get('p2p_chat_id')==config['recipient']['chat_id']]
if len(matches)!=1:raise SystemExit('BLOCKED: exact external recipient')
r=call('chat_readback',['im','+chat-messages-list','--chat-id',config['recipient']['chat_id'],'--as','user','--no-reactions','--page-size','5','--json'])
result={'sender_verified':True,'external_recipient_verified':True,'message_readback_verified':r.get('ok') is True,'upload_verified':False,'recipient_download_verified':False,'sent':False,'enabled':config['enabled']}
atomic_json(out/'preflight.json',result)
print(json.dumps(result,ensure_ascii=False))
raise SystemExit(0 if result['message_readback_verified'] else 2)
