#!/usr/bin/env python3
"""Persistent serial worker, status and launchd management for approved clips."""
import argparse,fcntl,json,os,plistlib,subprocess,sys,time,signal
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from liveclip.material_worker import Queue,process,config,enqueue_report,upload_batch
from liveclip.material_browser import Browser,NeedsLogin
from liveclip.material_backend import Backend
from liveclip.doubao_audio import atomic_json
DATA=ROOT/'data/material_worker';LABEL='com.canotwait.liveclip.material-worker'

def notify_login():
 # Local notification only. No Feishu or other external messaging.
 subprocess.run(['osascript','-e','display notification "请在专用 Chrome 窗口完成 LJ 千川登录，完成后队列会自动继续。" with title "切片素材队列需要登录"'],capture_output=True)

def run(once=False):
 stop=[False]
 signal.signal(signal.SIGTERM,lambda *_:stop.__setitem__(0,True))
 DATA.mkdir(parents=True,exist_ok=True)
 with (DATA/'worker.lock').open('a') as lock:
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:raise SystemExit('worker_already_running')
  q=Queue(DATA);browser=Browser(DATA/'chrome-profile');backend=Backend(ROOT,browser);last_browser=0;login_notified=False
  try:
   while True:
    state={'pid':os.getpid(),'checked_at':time.time(),'status':'paused'}
    if config(ROOT).get('enabled'):
     try:
      if time.time()-last_browser>60:
       browser.login_check();last_browser=time.time();login_notified=False
      state['status']='idle'
      cfg=config(ROOT)
      def admitted(j):
       allowed=cfg.get('active_keys');only=cfg.get('validation_only_key')
       return j['key'] in allowed if allowed is not None else not only or j['key']==only
      candidates=[j for j in q.all() if admitted(j) and j['status'] not in ('complete','tag_complete','upload_ready') and not j.get('video_id') and j.get('next_at',0)<=time.time()]
      if candidates and not stop[0]:
       atomic_json(DATA/'status.json',{**state,'status':'processing','stage':'parallel_upload','upload_concurrency':cfg.get('upload_concurrency',1)})
       backend.preflight(candidates[0])
       def factory():
        child=backend.upload_backend();child.preflight=child.upload_preflight;return child
       upload_batch(q,[j['key'] for j in candidates],factory,cfg.get('upload_concurrency',1))
      for j in q.all():
       if stop[0]:break
       cfg=config(ROOT);allowed=cfg.get('active_keys')
       if allowed is not None and j['key'] not in allowed:continue
       only=cfg.get('validation_only_key')
       if allowed is None and only and j['key']!=only:continue
       if j['status'] in ('complete','tag_complete') or j.get('next_at',0)>time.time():continue
       atomic_json(DATA/'status.json',{**state,'status':'processing','job':j['key']})
       result=process(q,j['key'],backend);state.update(status=result['status'],job=j['key'],error=result.get('error'))
       # One job per tick; shared API pacing remains authoritative.
       break
     except NeedsLogin as e:
      state.update(status='needs_login',error=str(e))
      if not login_notified:notify_login();login_notified=True
     except Exception as e:
      state.update(status='blocked',error=str(e) if isinstance(e,RuntimeError) else type(e).__name__)
      # Reopen only our own crashed/closed profile on the next tick.
      if type(e).__name__ in ('TargetClosedError','Error'):
       try:browser.close()
       except Exception:browser.context=None
      last_browser=0
    rows=q.all();state['counts']={s:sum(j['status']==s for j in rows) for s in sorted(set(j['status'] for j in rows))};state['checked_at']=time.time();atomic_json(DATA/'status.json',state)
    if once or stop[0] or (DATA/'reload_requested').exists():
     (DATA/'reload_requested').unlink(missing_ok=True)
     break
    time.sleep(15)
  finally:browser.close()

def install():
 DATA.mkdir(parents=True,exist_ok=True);logs=DATA/'logs';logs.mkdir(exist_ok=True)
 path=Path.home()/'Library/LaunchAgents'/f'{LABEL}.plist';path.parent.mkdir(exist_ok=True)
 payload={'Label':LABEL,'ProgramArguments':[str(ROOT/'.material-venv/bin/python'),str(Path(__file__).resolve()),'run'],'WorkingDirectory':str(ROOT),'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':30,'EnvironmentVariables':{'PYTHONUNBUFFERED':'1','PYTHONPATH':str(ROOT)},'StandardOutPath':str(logs/'stdout.log'),'StandardErrorPath':str(logs/'stderr.log')}
 with path.open('wb') as f:plistlib.dump(payload,f)
 domain=f'gui/{os.getuid()}'
 if subprocess.run(['launchctl','print',domain+'/'+LABEL],capture_output=True).returncode==0:raise SystemExit('Already loaded; configuration written, no duplicate worker started')
 subprocess.run(['launchctl','bootstrap',domain,str(path)],check=True)
 print(json.dumps({'installed':str(path),'label':LABEL}))

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('command',choices=['run','once','status','enqueue','install']);p.add_argument('report',nargs='?');a=p.parse_args()
 if a.command in ('run','once'):
  try:run(a.command=='once')
  except Exception as e:
   atomic_json(DATA/'status.json',{'status':'blocked','checked_at':time.time(),'error':type(e).__name__});raise
 elif a.command=='install':install()
 elif a.command=='enqueue':print(json.dumps(enqueue_report(ROOT,a.report)))
 else:
  state=json.loads((DATA/'status.json').read_text()) if (DATA/'status.json').exists() else {'status':'not_started'}
  print(json.dumps({'worker':state,'jobs':[{k:j.get(k) for k in ('key','status','error','verified_at')} for j in Queue(DATA).all()]},ensure_ascii=False,indent=2))
