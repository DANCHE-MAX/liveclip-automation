"""Persisted retry budgets for receipt-backed reads and reversible media work."""
import hashlib,json,time,errno,subprocess,math
from datetime import datetime,timezone
from pathlib import Path
from .doubao_audio import atomic_json
class RecoveryWait(RuntimeError):
 def __init__(self,reason,not_before):super().__init__(reason);self.not_before=not_before
class RecoveryExhausted(RuntimeError):pass

class RetryGate:
 def __init__(self,path,identity,clock=time.time):self.path=Path(path);self.identity=identity;self.clock=clock
 def state(self):
  s=json.loads(self.path.read_text()) if self.path.exists() else {'identity':self.identity,'failures':0,'not_before':0,'status':'new','history':[]}
  if s['identity']!=self.identity:raise ValueError('Recovery operation identity changed')
  return s
 def ready(self):
  s=self.state()
  if s['status']=='exhausted':raise RecoveryExhausted('Automatic recovery exhausted; inspect evidence')
  if s['not_before']>self.clock():raise RecoveryWait('Backoff before safe recovery',s['not_before'])
 def fail(self,reason):
  s=self.state();s['failures']+=1;s['history'].append({'at':self.clock(),'reason':reason});s['status']='waiting' if s['failures']<=3 else 'exhausted';s['not_before']=self.clock()+[60,120,240][min(s['failures']-1,2)];atomic_json(self.path,s)
  if s['status']=='exhausted':raise RecoveryExhausted('Automatic recovery exhausted; inspect evidence')
  raise RecoveryWait('Safe retry scheduled: '+reason,s['not_before'])
 def success(self):
  if self.path.exists():
   s=self.state();s.update(status='resolved',not_before=0);atomic_json(self.path,s)

def speech_retry_safe(state):
 if not state.get('request_id'):return False
 if state.get('status') in ('submitted','processing'):return True
 if state.get('status')!='needs_reconciliation':return False
 if state.get('error_type') in ('TimeoutError','URLError','ConnectionError','ConnectionResetError','RemoteDisconnected'):return True
 return state.get('error_type')=='HTTPError' and state.get('http_status') in (429,500,502,503,504)

def ark_authorization(folder,receipt,clock=time.time):
 receipt=Path(receipt);old=json.loads(receipt.read_text())
 if old.get('status')!='http_error' or old.get('http_status')!=429:return None
 folder=Path(folder);auth=folder/'authorization.json';plan=folder/'plan.json';sha=hashlib.sha256(receipt.read_bytes()).hexdigest()
 if auth.exists():
  a=json.loads(auth.read_text())
  if a['status']!='pending' or a['failed_receipt_sha256']!=sha:raise RecoveryExhausted('Ark429 retry consumed or receipt changed')
  return auth
 if not plan.exists():
  delay=60
  try:
   advertised=float(old.get('retry_after',60))
   if math.isfinite(advertised):delay=max(delay,advertised)
  except (ValueError,TypeError):
   from email.utils import parsedate_to_datetime
   try:delay=max(delay,parsedate_to_datetime(old['retry_after']).timestamp()-clock())
   except (KeyError,ValueError,TypeError,OverflowError):pass
  atomic_json(plan,{'receipt_sha256':sha,'request_key':old['request_key'],'not_before':clock()+delay})
 p=json.loads(plan.read_text())
 if p['receipt_sha256']!=sha:raise RecoveryExhausted('Ark429 receipt changed')
 if clock()<p['not_before']:raise RecoveryWait('Ark429 cooldown; one authorized retry',p['not_before'])
 atomic_json(auth,{'status':'pending','request_key':old['request_key'],'model':old['model'],'max_retries':1,'authorized_by':'user_approved_bounded_recovery_v1','authorized_at':datetime.now(timezone.utc).isoformat(),'failed_receipt_sha256':sha})
 return auth

def matching_receipt(cache,identity):
 expected={'model':identity['model'],'audio_sha256':identity['audio_sha256'],'image_sha256':identity['images'],'prompt_sha256':hashlib.sha256(identity['prompt'].encode()).hexdigest(),'system_prompt_sha256':hashlib.sha256(identity['system'].encode()).hexdigest()}
 found=[]
 for p in Path(cache).glob('*.json'):
  r=json.loads(p.read_text())
  if all(r.get(k)==v for k,v in expected.items()):found.append(p)
 if len(found)>1:raise ValueError('Ambiguous model recovery receipt')
 return found[0] if found else None

def media_operation(path,identity,operation,check):
 gate=RetryGate(path,identity);check();gate.ready()
 try:value=operation()
 except (subprocess.CalledProcessError,subprocess.TimeoutExpired) as e:gate.fail(type(e).__name__)
 except OSError as e:
  if e.errno in (errno.EINTR,errno.EAGAIN,errno.ETIMEDOUT):gate.fail(type(e).__name__)
  raise
 gate.success();return value

def enabled(root=None):
 root=Path(root) if root else Path(__file__).resolve().parents[1]
 p=root/'config/clip_recovery.json'
 return p.exists() and json.loads(p.read_text()).get('enabled') is True
