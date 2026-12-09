"""Doubao Speech 2.0 standard: one submit, resumable read-only queries."""
import fcntl,hashlib,json,uuid,wave
from pathlib import Path
from urllib.parse import urlsplit
import urllib.request
from .doubao_speech import credentials,validate_result
from .doubao_audio import atomic_json
SUBMIT='https://openspeech.bytedance.com/api/v3/auc/bigmodel/submit'
QUERY='https://openspeech.bytedance.com/api/v3/auc/bigmodel/query'
RESOURCE='volc.seedasr.auc'

def verify_audio_url(url,expected):
 parts=urlsplit(url)
 if parts.scheme!='https' or not parts.hostname or parts.username or parts.password:raise ValueError('HTTPS audio URL required')
 try:
  with urllib.request.urlopen(url,timeout=60) as response:data=response.read(20*1024*1024+1)
 except Exception:raise RuntimeError('Audio URL readback failed') from None
 if hashlib.sha256(data).hexdigest()!=expected:raise ValueError('Remote audio hash differs from local input')

def recognize_standard(audio,out,audio_url=None,before_submit=lambda:None):
 auth=credentials()
 if not auth:raise RuntimeError('needs_configuration: speech credentials')
 audio=Path(audio);sha=hashlib.sha256(audio.read_bytes()).hexdigest()
 if audio.stat().st_size>20*1024*1024:raise ValueError('Pilot audio exceeds 20 MiB')
 with wave.open(str(audio),'rb') as w:
  if (w.getnchannels(),w.getsampwidth(),w.getframerate())!=(1,2,16000):raise ValueError('Expected mono 16kHz PCM16 WAV')
  duration=w.getnframes()/w.getframerate()
 if not 0<duration<=7200:raise ValueError('Invalid duration')
 options={'model_name':'bigmodel','enable_itn':False,'enable_punc':True,'enable_ddc':False,'show_utterances':True}
 identity={'endpoint':SUBMIT,'resource':RESOURCE,'audio_sha256':sha,'duration':duration,'options':options}
 out=Path(out);out.mkdir(parents=True,exist_ok=True);receipt=out/'receipt.json'
 def normalized(raw):
  value=validate_result(raw,duration);value.update(provider='doubao_speech_2_standard',resource=RESOURCE,audio_sha256=sha);return value
 with (out/'request.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if receipt.exists():
   state=json.loads(receipt.read_text())
   if state['identity']!=identity:raise ValueError('Frozen request identity differs')
   if state['status']=='complete':
    data=(out/'response.json').read_bytes()
    if hashlib.sha256(data).hexdigest()!=state['response_sha256']:raise ValueError('Response changed')
    return normalized(json.loads(data))
   # Never retry a submission, even if its response was lost. Query saved ID.
   endpoint=QUERY;body={};phase='query'
  else:
   if not audio_url:raise RuntimeError('needs_audio_url: private storage signed HTTPS URL')
   before_submit();verify_audio_url(audio_url,sha);before_submit()
   state={'identity':identity,'request_id':str(uuid.uuid4()),'status':'submitting','audio_url_sha256':hashlib.sha256(audio_url.encode()).hexdigest()}
   endpoint=SUBMIT;phase='submit';body={'user':{'uid':'liveclip'},'audio':{'url':audio_url,'format':'wav','rate':16000,'bits':16,'channel':1},'request':options}
   atomic_json(receipt,state)
  headers={'Content-Type':'application/json',**auth,'X-Api-Resource-Id':RESOURCE,'X-Api-Request-Id':state['request_id']}
  if phase=='submit':headers['X-Api-Sequence']='-1'
  request=urllib.request.Request(endpoint,data=json.dumps(body).encode(),headers=headers)
  try:
   with urllib.request.urlopen(request,timeout=60) as response:
    code=response.headers.get('X-Api-Status-Code');state.update(provider_status=code,log_id=response.headers.get('X-Tt-Logid'),last_phase=phase);raw=json.load(response)
   if phase=='submit':
    if code!='20000000':raise ValueError('Submission rejected')
    state['status']='submitted';atomic_json(receipt,state);return {'status':'pending','request_id':state['request_id']}
   if code in ('20000001','20000002'):
    state['status']='processing';atomic_json(receipt,state);return {'status':'pending','request_id':state['request_id']}
   if code!='20000000':raise ValueError('Query did not report success')
   atomic_json(out/'response.json',{'audio_info':raw['audio_info'],'result':raw['result']})
   result=normalized(raw);atomic_json(out/'transcript.json',result)
   state.update(status='complete',response_sha256=hashlib.sha256((out/'response.json').read_bytes()).hexdigest());atomic_json(receipt,state);return result
  except Exception as error:
   state.update(status='needs_reconciliation',last_phase=phase,error_type=type(error).__name__,http_status=getattr(error,'code',None));atomic_json(receipt,state)
   raise RuntimeError('Speech '+phase+' not verified; saved task ID retained, no resubmission') from None
