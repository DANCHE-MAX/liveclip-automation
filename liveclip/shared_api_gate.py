"""Shared local transport lane, per-application cooldown and bounded priority queue.

Version 1 is copied identically into each client package; runtime state is common.
No credentials, request bodies, account identifiers or tokens are persisted.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
import re
from datetime import datetime,timezone
from pathlib import Path
import threading
import time
import urllib.error
import uuid

DEFAULT_ROOT=Path.home()/'Library/Application Support/CANOTWAIT/QianchuanApiRuntime'
INTERVAL=5.0
RATE_CODES={40100,40110,429,50000}
_ACTIVE='_canotwait_qianchuan_lane_v1'
GATE_VERSION='3-coordinated-windows'


def _number(value):
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0:
        raise RuntimeError('pacing_state_invalid')
    return value


def _read(path,default):
    if not path.exists():return dict(default)
    try:
        value=json.loads(path.read_text())
        if not isinstance(value,dict) or value.get('format')!=1:raise ValueError()
        return value
    except FileNotFoundError:return dict(default)
    except (ValueError,TypeError):raise RuntimeError('pacing_state_invalid') from None


def _save(path,value):
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    with temporary.open('w') as f:
        json.dump(dict(value,format=1),f);f.flush();os.fsync(f.fileno())
    temporary.replace(path)


class Slot:
    def __init__(self):self.code=None;self.retry_after=0;self.method=None;self.endpoint=None;self.source=None;self.request_id=None

    def describe(self,method,endpoint,source=None):
        if method in ('GET','POST'):self.method=method
        if isinstance(endpoint,str) and re.fullmatch(r'/open_api/[A-Za-z0-9_./-]{1,180}',endpoint) and not re.search(r'\d{10,}',endpoint):self.endpoint=endpoint
        if self.source is None and isinstance(source,str) and re.fullmatch(r'[A-Za-z_]{1,64}',source):self.source=source
    def result(self,value,retry_after=None):
        if isinstance(value,dict):
            code=value.get('code')
            if not isinstance(code,int) or isinstance(code,bool):code=None
            request_id=value.get('request_id')
            if isinstance(request_id,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}',request_id):self.request_id=request_id
            if code in RATE_CODES or self.code not in RATE_CODES:self.code=code
            if retry_after is None:retry_after=value.get('_retry_after_seconds')
        if retry_after is not None:
            try:
                seconds=float(retry_after)
                if math.isfinite(seconds):self.retry_after=max(self.retry_after,seconds,0)
            except (TypeError,ValueError):pass


class SharedGate:
    def __init__(self,root=None,app_id='local',*,priority=5,clock=time.time,sleep=time.sleep,max_wait=120,traffic_class="normal"):
        self.root=Path(root) if root is not None else Path(os.environ.get('CANOTWAIT_QC_GATE_ROOT',DEFAULT_ROOT));self.scope=hashlib.sha256(str(app_id).encode()).hexdigest()[:20]
        self.priority=int(priority);self.clock=clock;self.sleep=sleep;self.max_wait=max_wait
        if traffic_class not in ("normal","control","sampler","bulk"):raise ValueError("invalid_traffic_class")
        self.traffic_class=traffic_class

    def run(self,operation,remaining=None,*,method=None,endpoint=None,source=None):
        with self.request(remaining) as slot:
            slot.describe(method,endpoint,source)
            value=operation();slot.result(value);return value

    def _prepare(self):
        for p in (self.root,self.root/'apps',self.root/'waiting'):p.mkdir(mode=0o700,parents=True,exist_ok=True)

    @contextmanager
    def _lock(self,remaining=None):
        started=self.clock()
        with (self.root/'lane.lock').open('a') as f:
            while True:
                try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);break
                except BlockingIOError:
                    if remaining and remaining()<=.1:raise RuntimeError('time_budget')
                    if self.clock()-started>=self.max_wait:raise RuntimeError('pacing_busy')
                    self.sleep(.05)
            try:yield
            finally:fcntl.flock(f,fcntl.LOCK_UN)

    def _policy(self):
        value=_read(self.root/'policy.json',{'interval_seconds':INTERVAL,'cooldown_base_seconds':30,'cooldown_cap_seconds':300})
        for key,low,high in [('interval_seconds',5,60),('cooldown_base_seconds',30,3600),('cooldown_cap_seconds',30,86400)]:
            number=_number(value.get(key))
            if not low<=number<=high:raise RuntimeError('pacing_policy_invalid')
        if value['cooldown_cap_seconds']<value['cooldown_base_seconds']:raise RuntimeError('pacing_policy_invalid')
        return value

    def _audit(self,event,slot,started,policy):
        folder=self.root/'audit';folder.mkdir(mode=0o700,exist_ok=True)
        value={'event':event,'gate_version':GATE_VERSION,'scope':self.scope,'pid':os.getpid(),'priority':self.priority,
               'started_at':started,'at':self.clock(),'interval_seconds':policy['interval_seconds'],'traffic_class':self.traffic_class,
               'method':slot.method,'endpoint':slot.endpoint,'source':slot.source,'api_code':slot.code,'request_id':slot.request_id}
        path=folder/(datetime.fromtimestamp(started,timezone.utc).strftime('%Y-%m-%d')+'.jsonl')
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
        with os.fdopen(fd,'w') as f:f.write(json.dumps(value,allow_nan=False)+'\n');f.flush();os.fsync(f.fileno())

    def _state(self):
        state=_read(self.root/'apps'/(self.scope+'.json'),{'cooldown_until':0,'failures':0})
        _number(state.get('cooldown_until'));_number(state.get('failures'))
        return state

    def defer_until(self,until,remaining=None):
        """Import an existing cooldown without shortening it; no request is sent."""
        self._prepare();until=_number(until)
        def apply():
            old=self._state();old['cooldown_until']=max(old['cooldown_until'],until)
            _save(self.root/'apps'/(self.scope+'.json'),old)
        active=getattr(threading.current_thread(),_ACTIVE,{})
        if active.get('root')==str(self.root.resolve()):apply()
        else:
            with self._lock(remaining):apply()

    def _admission_at(self,now,traffic_class,scope=None):
        cfg=_read(self.root/'coordination.json',{'enabled':False})
        if not cfg.get('enabled') or (scope or self.scope)!=cfg.get('scope') or traffic_class=='control':return now
        begin=_number(cfg['starts_at']);end=_number(cfg['ends_at'])
        if now<begin or now>=end:return now
        sample=_number(cfg.get('sample_seconds',300));deferred=_number(cfg.get('deferred_sample_seconds',480))
        duration=_number(cfg.get('bulk_request_seconds',90))+5
        if not 60<=sample<=600 or not sample<=deferred<=600 or not 5<=duration<=125:raise RuntimeError('coordination_policy_invalid')
        windows=cfg.get('control_windows',[])
        for pair in windows:
            if len(pair)!=2 or _number(pair[1])<=_number(pair[0]):raise RuntimeError('coordination_policy_invalid')
        candidate=now
        for _ in range(32):
            if candidate>=end:return max(now,end)
            clash=next((pair for pair in windows if pair[0]<=candidate<pair[1]),None)
            if clash:candidate=clash[1];continue
            if traffic_class=='sampler':return candidate
            bucket=math.floor(candidate/600)*600
            hour=datetime.fromtimestamp(bucket,timezone.utc).hour
            beijing_hour=(hour+8)%24
            reserve=deferred if beijing_hour in cfg.get('deferred_sample_hours',[]) else sample
            opened=bucket+reserve
            if candidate<opened:candidate=opened;continue
            boundary=bucket+600
            for low,high in windows:
                if low>candidate:boundary=min(boundary,low)
            if candidate+duration>boundary:
                candidate=boundary
                # At a bucket edge the next iteration applies its reservation.
                continue
            return candidate
        raise RuntimeError('coordination_window_unavailable')

    def _eligible(self,now):
        rows=[]
        for path in (self.root/'waiting').glob('*.json'):
            value=_read(path,{})
            try:
                if now>value.get('expires_at',value['created_at']+300):continue
                os.kill(value['pid'],0)
                state=_read(self.root/'apps'/(value['scope']+'.json'),{'cooldown_until':0})
                if _number(state['cooldown_until'])>now:continue
                traffic=value.get('traffic_class','normal')
                if self._admission_at(now,traffic,value['scope'])>now:continue
                # Aging applies within ordinary work; explicit control always stays first.
                priority=0 if now-value['created_at']>=60 else value['priority']
                rows.append((0 if traffic=='control' else 1,priority,value['created_at'],path.name))
            except (KeyError,ProcessLookupError,PermissionError):continue
        return min(rows)[3] if rows else None

    @contextmanager
    def request(self,remaining=None):
        self._prepare()
        active=getattr(threading.current_thread(),_ACTIVE,{})
        if active.get('root')==str(self.root.resolve()):
            if active.get('scope')!=self.scope:raise RuntimeError('nested_application_scope_mismatch')
            yield active['slot'];return
        ticket=self.root/'waiting'/(uuid.uuid4().hex+'.json');started=self.clock()
        _save(ticket,{'pid':os.getpid(),'scope':self.scope,'priority':self.priority,'traffic_class':self.traffic_class,'created_at':started,'expires_at':started+self.max_wait+60})
        try:
            while True:
                wait=.05
                with self._lock(remaining):
                    now=self.clock();state=self._state();policy=self._policy()
                    lane=_read(self.root/'lane.json',{'next_allowed_at':0})
                    ready=max(_number(lane['next_allowed_at']),state['cooldown_until'],self._admission_at(now,self.traffic_class))
                    wait=max(0,ready-now)
                    if remaining and wait+.1>=remaining():raise RuntimeError('time_budget')
                    if wait<=0 and self._eligible(now)==ticket.name:
                        ticket.unlink();slot=Slot()
                        _save(self.root/'lane.json',{'next_allowed_at':now+policy['interval_seconds']})
                        self._audit('start',slot,now,policy)
                        setattr(threading.current_thread(),_ACTIVE,{'root':str(self.root.resolve()),'scope':self.scope,'slot':slot})
                        try:
                            try:yield slot
                            except Exception as exc:
                                status=getattr(exc,'http_status',None) or getattr(exc,'code',None)
                                api_code=getattr(exc,'api_code',None)
                                if status==429:
                                    slot.code=429
                                    headers=getattr(exc,'headers',None)
                                    if headers:slot.result({'code':429},headers.get('Retry-After'))
                                elif api_code in RATE_CODES:slot.code=api_code
                                elif (isinstance(status,int) and status>=500) or isinstance(exc,(TimeoutError,ConnectionError)) or (isinstance(exc,urllib.error.URLError) and not isinstance(exc,urllib.error.HTTPError)):slot.code=50000
                                raise
                        finally:
                            try:
                                current=self._state()
                                if slot.code in RATE_CODES:
                                    failures=min(int(current['failures'])+1,5)
                                    delay=max(min(policy['cooldown_cap_seconds'],policy['cooldown_base_seconds']*2**(failures-1)),slot.retry_after)
                                    current.update(cooldown_until=max(current['cooldown_until'],self.clock()+delay),failures=failures)
                                elif slot.code==0:current['failures']=0
                                _save(self.root/'apps'/(self.scope+'.json'),current)
                                _save(self.root/'lane.json',{'next_allowed_at':self.clock()+policy['interval_seconds']})
                                try:self._audit('finish',slot,now,policy)
                                except OSError:
                                    # The operation's known result must reach its caller,
                                    # especially a successful credential rotation.
                                    import sys
                                    try:sys.stderr.write(json.dumps({'event':'pacing_audit_failed','stage':'finish','gate_version':GATE_VERSION,'scope':self.scope,'pid':os.getpid()})+'\n')
                                    except OSError:pass
                            finally:setattr(threading.current_thread(),_ACTIVE,{})
                        return
                # Never hold the global lane while one application is cooling.
                if self.clock()-started>=self.max_wait:raise RuntimeError('pacing_busy')
                if remaining and remaining()<=.1:raise RuntimeError('time_budget')
                self.sleep(min(wait if wait>0 else .05,1))
        finally:
            if ticket.exists():ticket.unlink()


def describe_current(method,endpoint,source=None):
    active=getattr(threading.current_thread(),_ACTIVE,{})
    if active.get('slot'):active['slot'].describe(method,endpoint,source)
