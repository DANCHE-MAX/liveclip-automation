"""Durable, single-submission Ark Responses audio/image review."""
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
from pathlib import Path
import time
import urllib.error
import urllib.request
from .model import decode_json
from .workflow_locks import WorkflowHeld

ENDPOINT = 'https://ark.cn-beijing.volces.com/api/v3/responses'
PACING_ROOT = Path(__file__).resolve().parents[1] / 'data' / 'ark_pacing'


def atomic_json(path, data):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix(path.suffix+'.tmp')
    with temporary.open('w',encoding='utf8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2);f.flush()
        import os
        os.fsync(f.fileno())
    temporary.replace(path)


@contextmanager
def request_slot(interval, root=None, clock=time.time, sleep=time.sleep):
    if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not math.isfinite(interval) or not 0 <= interval <= 3600:
        raise ValueError('Invalid Ark request interval')
    if not interval:
        yield
        return
    root = Path(root) if root is not None else PACING_ROOT
    root.mkdir(parents=True, exist_ok=True)
    state_path = root / 'state.json'
    with (root / 'request.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        until = json.loads(state_path.read_text())['next_allowed_at'] if state_path.exists() else 0
        if isinstance(until, bool) or not isinstance(until, (int, float)) or not math.isfinite(until) or until < 0:
            raise RuntimeError('Invalid Ark pacing state')
        while until > clock():
            sleep(min(1, until - clock()))
        try:
            yield
        finally:
            atomic_json(state_path, {'next_allowed_at': clock() + interval, 'interval_seconds': interval})


def review_cached(client, prompt, audio, cache, images=(), max_output_tokens=14000, schema=None,
                  retry_authorization=None, min_interval_seconds=0, before_submit=None, system_prompt=None):
    if client.provider!='doubao': raise ValueError('Ark audio requires the Doubao client')
    key=client.get_key()
    if not key: raise RuntimeError('needs_configuration: local ARK_API_KEY')
    audio=Path(audio) if audio is not None else None
    cache=Path(cache);cache.mkdir(parents=True,exist_ok=True)
    data=audio.read_bytes() if audio is not None else None
    audio_hash=hashlib.sha256(data).hexdigest() if data is not None else None
    signature={'model':client.model,'audio_sha256':audio_hash,'prompt':prompt,
               'image_sha256':[hashlib.sha256(s.encode()).hexdigest() for s in images],
               'max_output_tokens':max_output_tokens,'thinking':'disabled','schema':schema,'json_format_version':1}
    if system_prompt is not None:
        if not isinstance(system_prompt,str) or not system_prompt.strip():raise ValueError('Nonempty system prompt required')
        signature['system_prompt']=system_prompt
    request_key=hashlib.sha256(json.dumps(signature,sort_keys=True).encode()).hexdigest()
    path=cache/(request_key+'.json')
    with (cache/(request_key+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        previous_attempts = []
        authorization_path = None
        if path.exists():
            old=json.loads(path.read_text())
            if old.get('status')=='complete': return old['decision']
            if old.get('status') != 'not_submitted':
                if retry_authorization is None or old.get('status') != 'http_error' or old.get('http_status') != 429:
                    raise RuntimeError('Ark request requires reconciliation; do not resubmit: '+request_key)
                authorization_path = Path(retry_authorization)
                auth = json.loads(authorization_path.read_text())
                if not (auth.get('status') == 'pending' and auth.get('request_key') == request_key
                        and auth.get('model') == client.model and type(auth.get('max_retries')) is int
                        and auth['max_retries'] == 1 and auth.get('authorized_by') and auth.get('authorized_at')
                        and auth.get('failed_receipt_sha256') == hashlib.sha256(path.read_bytes()).hexdigest()):
                    raise RuntimeError('Ark retry authorization invalid or already consumed')
                auth.update(status='consumed', consumed_at=datetime.now(timezone.utc).isoformat())
                atomic_json(authorization_path, auth)
                previous_attempts = [old]
        content=[]
        if audio is not None:
            mime={'wav':'audio/wav','mp3':'audio/mpeg','m4a':'audio/x-m4a'}.get(audio.suffix[1:].lower())
            if mime is None: raise ValueError('Unsupported audio format')
            content.append({'type':'input_audio','audio_url':'data:'+mime+';base64,'+base64.b64encode(data).decode()})
        content.extend({'type':'input_image','image_url':s} for s in images)
        content.append({'type':'input_text','text':prompt})
        body={'model':client.model,'thinking':{'type':'disabled'},'max_output_tokens':max_output_tokens,
              'input':[{'role':'user','content':content}]}
        if system_prompt is not None:
            body['input'].insert(0,{'role':'system','content':[{'type':'input_text','text':system_prompt}]})
        body['text']={'format':{'type':'json_schema','name':'liveclip_result','strict':True,'schema':schema} if schema else {'type':'json_object'}}
        record={'status':'queued','request_key':request_key,'model':client.model,'audio_sha256':audio_hash,
                'prompt_sha256':hashlib.sha256(prompt.encode()).hexdigest(),'image_sha256':signature['image_sha256'],
                'queued_at':datetime.now(timezone.utc).isoformat()}
        if system_prompt is not None:
            record['system_prompt_sha256']=hashlib.sha256(system_prompt.encode()).hexdigest()
        if previous_attempts:
            record.update(previous_attempts=previous_attempts, retry_authorization=str(authorization_path.resolve()))
        if before_submit:before_submit()
        atomic_json(path,record);started=time.monotonic()
        req=urllib.request.Request(ENDPOINT,data=json.dumps(body,ensure_ascii=False).encode(),
                                  headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        try:
            with request_slot(min_interval_seconds):
                if before_submit:before_submit()
                record.update(status='sending', submitted_at=datetime.now(timezone.utc).isoformat())
                atomic_json(path, record)
                started = time.monotonic()
                with urllib.request.urlopen(req,timeout=240) as response:
                    result=json.load(response)
                    record['request_id']=getattr(response,'headers',{}).get('x-request-id')
        except WorkflowHeld:
            record.update(status='not_submitted', reason='paused_before_network')
            atomic_json(path,record)
            raise
        except urllib.error.HTTPError as error:
            record.update(status='http_error',http_status=error.code,elapsed_seconds=time.monotonic()-started)
            headers = error.headers or {}
            record.update(request_id=headers.get('x-request-id') or headers.get('x-tt-logid'),
                          retry_after=headers.get('Retry-After'))
            try:
                details = json.loads(error.read(16384)).get('error', {})
                if isinstance(details, dict):
                    for field in ('code', 'message'):
                        if isinstance(details.get(field), str):
                            record['error_' + field] = details[field].replace(key, '[REDACTED]')[:2000]
            except (OSError, ValueError, AttributeError):
                pass
            atomic_json(path,record)
            raise RuntimeError('doubao_http_error_'+str(error.code)) from None
        except (urllib.error.URLError,TimeoutError,OSError):
            record.update(status='result_uncertain',elapsed_seconds=time.monotonic()-started)
            atomic_json(path,record)
            raise RuntimeError('doubao_result_uncertain; inspect before retry') from None
        record.update(response=result,elapsed_seconds=time.monotonic()-started)
        atomic_json(path,record)
        client.usage.append({**result.get('usage',{}),'response_id':result.get('id'),
                             'request_id':record['request_id'],'submitted_at':record['submitted_at'],
                             'elapsed_seconds':record['elapsed_seconds'],'audio_sha256':audio_hash,
                             'receipt_path':str(path.resolve())})
        if result.get('status')!='completed' or result.get('model')!=client.model:
            record['status']='incomplete_or_wrong_model';atomic_json(path,record)
            raise ValueError('Ark response incomplete or model differs')
        text='\n'.join(c.get('text','') for item in result.get('output',[])
                       for c in item.get('content',[]) if c.get('type')=='output_text').strip()
        try:
            decision=decode_json(text)
        except ValueError:
            record['status']='invalid_json';atomic_json(path,record)
            raise ValueError('Invalid Ark JSON; preserve receipt, no automatic retry') from None
        record.update(status='complete',decision=decision);atomic_json(path,record)
        return decision
