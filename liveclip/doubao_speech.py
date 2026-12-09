"""Opt-in Doubao Speech flash adapter. No Ark-key fallback or automatic retry."""
import argparse,base64,fcntl,hashlib,json,os,uuid,wave
from pathlib import Path
import urllib.request
from .doubao_audio import atomic_json
from .asr_validation import normalize
from .doubao_product import similarity
ROOT=Path(__file__).resolve().parents[1]
ENDPOINT='https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash'
RESOURCE='volc.bigasr.auc_turbo'
KEY_FILE=ROOT/'.secrets/doubao_speech_api_key'

def credentials():
 key=os.environ.get('DOUBAO_SPEECH_API_KEY','').strip()
 if not key and KEY_FILE.is_file():key=KEY_FILE.read_text().strip()
 if key:return {'X-Api-Key':key}
 app=os.environ.get('DOUBAO_SPEECH_APP_ID','').strip();access=os.environ.get('DOUBAO_SPEECH_ACCESS_TOKEN','').strip()
 return {'X-Api-App-Key':app,'X-Api-Access-Key':access} if app and access else {}

def validate_result(raw,duration):
 info=raw['audio_info'];reported=info['duration']
 if type(reported) not in (int,float) or not 0<reported<=7200000 or abs(reported/1000-duration)>.25:raise ValueError('Response audio duration differs')
 result=raw['result'];text=result['text'];words=[];previous=0
 if not isinstance(text,str) or not normalize(text):raise ValueError('No recognized text')
 for u in result['utterances']:
  ua,ub=u['start_time'],u['end_time']
  if type(ua)!=int or type(ub)!=int or not 0<=ua<ub<=duration*1000+50:raise ValueError('Invalid utterance times')
  local=[]
  for w in u.get('words',[]):
   a,b=w['start_time'],w['end_time'];s=w['text']
   if isinstance(s,str) and not s.strip():continue
   if not isinstance(s,str) or type(a)!=int or type(b)!=int or not ua<=a<b<=ub or a<previous:raise ValueError('Invalid or non-monotonic word times')
   previous=b
   if normalize(s):words.append({'text':s,'start':a/1000,'end':b/1000});local.append(s)
  if normalize(''.join(local))!=normalize(u['text']):raise ValueError('Word text coverage differs; no synthetic timestamps')
 if not words or normalize(''.join(w['text'] for w in words))!=normalize(text):raise ValueError('Word timestamps missing or incomplete')
 return {'provider':'doubao_speech_flash','resource':RESOURCE,'text':text,'duration':duration,'words':words,'timing_source':'provider_word_timestamps'}

def locate(transcript,reference):
 ref=normalize(reference);text=normalize(transcript['text'])
 if len(ref)<12:raise ValueError('Reference too short for unique anchors')
 first,last=ref[:12],ref[-12:]
 if text.count(first)!=1 or text.count(last)!=1:raise ValueError('Missing or ambiguous source anchors')
 a=text.index(first);b=text.index(last)+len(last)
 if b<=a:raise ValueError('Reversed anchors')
 score=similarity(ref,text[a:b])
 if score<.9:raise ValueError('Reference differs from timestamped ASR')
 starts={};ends={};cursor=0
 for w in transcript['words']:
  starts[cursor]=w['start'];cursor+=len(normalize(w['text']));ends[cursor]=w['end']
 if a not in starts or b not in ends:raise ValueError('Anchor inside a word; cannot invent sub-word time')
 start,end=starts[a],ends[b]
 if not 0<end-start<=60:raise ValueError('Invalid or over-60s span')
 return {'start':start,'end':end,'reference':reference,'recognized_text':text[a:b],'similarity':score,'timing_source':'provider_word_timestamps','requires_actual_clip_asr_and_audiovisual_review':True}

def recognize(audio,out,before_submit=lambda:None):
 auth=credentials()
 if not auth:raise RuntimeError('needs_configuration: DOUBAO_SPEECH_API_KEY or .secrets/doubao_speech_api_key')
 audio=Path(audio);data=audio.read_bytes()
 if len(data)>20*1024*1024:raise ValueError('Adapter limits inline WAV to 20 MiB')
 with wave.open(str(audio),'rb') as w:
  if (w.getnchannels(),w.getsampwidth(),w.getframerate())!=(1,2,16000):raise ValueError('Expected mono 16kHz PCM16 WAV')
  duration=w.getnframes()/w.getframerate()
 if not 0<duration<=7200:raise ValueError('Invalid audio duration')
 options={'model_name':'bigmodel','enable_itn':False,'enable_punc':True,'enable_ddc':False,'show_utterances':True}
 identity={'endpoint':ENDPOINT,'resource':RESOURCE,'audio_sha256':hashlib.sha256(data).hexdigest(),'duration':duration,'options':options}
 out=Path(out);out.mkdir(parents=True,exist_ok=True);receipt=out/'receipt.json'
 with (out/'request.lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  if receipt.exists():
   old=json.loads(receipt.read_text())
   if old['identity']!=identity:raise ValueError('Frozen speech request identity differs')
   if old['status']=='complete':
    raw=json.loads((out/'response.json').read_text())
    if hashlib.sha256((out/'response.json').read_bytes()).hexdigest()!=old['response_sha256']:raise ValueError('Saved response changed')
    normalized=validate_result(raw,duration);normalized['audio_sha256']=identity['audio_sha256'];return normalized
   raise RuntimeError('Speech request requires reconciliation; do not resubmit')
  before_submit();request_id=str(uuid.uuid4());state={'identity':identity,'request_id':request_id,'status':'inflight'}
  body={'user':{'uid':'liveclip'},'audio':{'data':base64.b64encode(data).decode()},'request':options}
  request=urllib.request.Request(ENDPOINT,data=json.dumps(body).encode(),headers={'Content-Type':'application/json',**auth,'X-Api-Resource-Id':RESOURCE,'X-Api-Request-Id':request_id,'X-Api-Sequence':'-1'})
  atomic_json(receipt,state)
  try:
   with urllib.request.urlopen(request,timeout=180) as response:
    state['provider_status']=response.headers.get('X-Api-Status-Code');state['log_id']=response.headers.get('X-Tt-Logid');raw=json.load(response)
   if state['provider_status']!='20000000':raise ValueError('Provider did not report success')
   # Persist provider content before timestamp validation. Never synthesize times.
   atomic_json(out/'response.json',{'audio_info':raw['audio_info'],'result':raw['result']})
   normalized=validate_result(raw,duration);normalized['audio_sha256']=identity['audio_sha256'];atomic_json(out/'transcript.json',normalized)
   state.update(status='complete',response_sha256=hashlib.sha256((out/'response.json').read_bytes()).hexdigest());atomic_json(receipt,state);return normalized
  except Exception as error:
   if isinstance(error,urllib.error.HTTPError):
    state['http_status']=error.code
    state['provider_status']=error.headers.get('X-Api-Status-Code')
    state['log_id']=error.headers.get('X-Tt-Logid')
    message=error.headers.get('X-Api-Message','')
    for secret in auth.values():message=message.replace(secret,'[redacted]')
    state['provider_message']=message[:500]
   state.update(status='needs_reconciliation',error_type=type(error).__name__);atomic_json(receipt,state)
   raise RuntimeError('Speech call did not complete verified; inspect local receipt, no automatic retry') from None

def main():
 parser=argparse.ArgumentParser();parser.add_argument('action',choices=['configure','preflight','recognize','locate']);parser.add_argument('--audio',type=Path);parser.add_argument('--output',type=Path);parser.add_argument('--audio-url-file',type=Path);parser.add_argument('--transcript',type=Path);parser.add_argument('--reference',type=Path);args=parser.parse_args()
 if args.action=='configure':
  import getpass
  key=getpass.getpass('Doubao Speech API Key (hidden): ').strip()
  if not key:raise ValueError('Empty key')
  KEY_FILE.parent.mkdir(exist_ok=True)
  fd=os.open(KEY_FILE,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  with os.fdopen(fd,'w') as f:f.write(key+'\n')
  print('Speech key saved locally; existing Ark configuration unchanged');return
 if args.action=='preflight':
  from .doubao_speech_standard import RESOURCE as standard_resource,SUBMIT
  print(json.dumps({'configured':bool(credentials()),'resource':standard_resource,'endpoint':SUBMIT,'requires_audio_url':True,'network_called':False,'key_file':str(KEY_FILE)}));return
 if args.action=='recognize':
  if not args.audio or not args.output:parser.error('--audio and --output required')
  from .workflow_locks import hold_resources
  from .temporal_pilot.discovery import check_execution
  with hold_resources(ROOT,['clipping'],'doubao_speech_trial'):
   from .doubao_speech_standard import recognize_standard
   url=args.audio_url_file.read_text().strip() if args.audio_url_file else None
   r=recognize_standard(args.audio,args.output,url,lambda:check_execution(ROOT))
  print(json.dumps(r if r.get('status')=='pending' else {'status':'complete','words':len(r['words']),'duration':r['duration']}));return
 if not args.transcript or not args.reference or not args.output:parser.error('--transcript, --reference and --output required')
 result=locate(json.loads(args.transcript.read_text()),args.reference.read_text().strip());atomic_json(args.output,result);print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
