"""Private TOS audio handoff. Credentials and signed URLs are never printed."""
import argparse,json,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
KEY_FILE=ROOT/'.secrets/tos_credentials.json'
CONFIG=ROOT/'config/tos_audio.json'
def credentials(path=KEY_FILE):
 data=json.loads(path.read_text()) if path.exists() else {}
 ak=os.environ.get('TOS_ACCESS_KEY_ID',data.get('access_key_id','')).strip()
 sk=os.environ.get('TOS_SECRET_ACCESS_KEY',data.get('secret_access_key','')).strip()
 return {'access_key_id':ak,'secret_access_key':sk} if ak and sk else None

def load_config(path=CONFIG):
 c=json.loads(path.read_text())
 if c['region']!='cn-shanghai' or c['endpoint']!='https://tos-cn-shanghai.volces.com' or c['bucket']!='clip-1':raise ValueError('Configuration differs from authorized bucket')
 if c['prefix']!='speech-input/' or not c['require_private_object'] or not 3600<=c['expires_seconds']<=86400:raise ValueError('Invalid private audio policy')
 return c


def upload_audio(audio,out,before_submit=lambda:None,client=None):
 import tos,hashlib,fcntl,urllib.request,urllib.error
 from .doubao_audio import atomic_json
 from .doubao_speech_standard import verify_audio_url
 c=load_config();audio=Path(audio);data=audio.read_bytes()
 if not 0<len(data)<=20*1024*1024:raise ValueError('Audio size outside pilot limit')
 sha=hashlib.sha256(data).hexdigest();key=c['prefix']+sha+'.wav'
 if client is None:
  auth=credentials()
  if not auth:raise RuntimeError('needs_configuration: TOS AccessKey ID and Secret Access Key')
  client=tos.TosClientV2(auth['access_key_id'],auth['secret_access_key'],endpoint=c['endpoint'],region=c['region'],max_retry_count=0)
 identity={'bucket':c['bucket'],'region':c['region'],'key':key,'sha256':sha,'size':len(data)}
 out=Path(out);out.mkdir(parents=True,exist_ok=True);receipt=out/'upload.json'
 with (out/'upload.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if receipt.exists():
   old=json.loads(receipt.read_text())
   if old['identity']!=identity:raise ValueError('Upload identity changed')
   if old['status']!='complete':raise RuntimeError('Upload requires reconciliation; do not repeat')
  else:
   before_submit();atomic_json(receipt,{'identity':identity,'status':'inflight'})
   try:
    client.put_object(c['bucket'],key,content=data,content_length=len(data),content_type='audio/wav',acl=tos.ACLType.ACL_Private,forbid_overwrite=True,meta={'sha256':sha})
    atomic_json(receipt,{'identity':identity,'status':'complete'})
   except Exception as e:
    atomic_json(receipt,{'identity':identity,'status':'needs_reconciliation','error_type':type(e).__name__})
    raise RuntimeError('Upload not verified; no automatic retry') from None
  acl=client.get_object_acl(c['bucket'],key)
  if not acl.owner or not acl.owner.id or any(g.grantee.id!=acl.owner.id for g in acl.grants):raise ValueError('Object ACL is not owner-only')
  unsigned='https://'+c['bucket']+'.tos-'+c['region']+'.volces.com/'+key
  try:
   with urllib.request.urlopen(urllib.request.Request(unsigned,method='HEAD'),timeout=30):pass
  except urllib.error.HTTPError as e:
   if e.code!=403:raise RuntimeError('Anonymous privacy check inconclusive') from None
  else:raise ValueError('Object readable without signature')
  signed=client.pre_signed_url(tos.HttpMethodType.Http_Method_Get,c['bucket'],key=key,expires=c['expires_seconds']).signed_url
  verify_audio_url(signed,sha)
  atomic_json(out/'verification.json',{'identity':identity,'private_acl_verified':True,'anonymous_access_denied':True,'remote_bytes_verified':True,'expires_seconds':c['expires_seconds']})
  return signed

def main():
 p=argparse.ArgumentParser();p.add_argument('action',choices=['configure','preflight']);a=p.parse_args();c=load_config()
 if a.action=='configure':
  import getpass
  ak=getpass.getpass('TOS AccessKey ID (hidden): ').strip();sk=getpass.getpass('TOS Secret Access Key (hidden): ').strip()
  if not ak or not sk:raise ValueError('Both credential fields required')
  KEY_FILE.parent.mkdir(exist_ok=True)
  fd=os.open(KEY_FILE,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  with os.fdopen(fd,'w') as f:json.dump({'access_key_id':ak,'secret_access_key':sk},f)
  print('TOS credentials saved locally');return
 print(json.dumps({'bucket':c['bucket'],'region':c['region'],'credentials_configured':bool(credentials()),'network_called':False}))
if __name__=='__main__':main()
