#!/usr/bin/env python3
"""Persistent serial worker, status and launchd management for approved clips."""
import argparse,json,os,plistlib,subprocess,sys,time,signal
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from liveclip.material_worker import Queue,config,enqueue_report,job_admitted
from liveclip.material_browser import Browser,NeedsLogin
from liveclip.material_backend import Backend
from liveclip.doubao_audio import atomic_json
DATA=ROOT/'data/material_worker';LABEL='com.canotwait.liveclip.material-worker'

def run(once=False):
 from liveclip.material_unattended import try_worker_lock,activate,cycle
 stop=[False]
 signal.signal(signal.SIGTERM,lambda *_:stop.__setitem__(0,True))
 DATA.mkdir(parents=True,exist_ok=True)
 while not stop[0]:
  with try_worker_lock(ROOT) as acquired:
   if not acquired:
    atomic_json(DATA/'service_status.json',{'status':'waiting_for_existing_worker','pid':os.getpid(),'checked_at':time.time(),'writes':0})
    if once:return
   else:
    activate(ROOT)
    q=Queue(DATA);browser=Browser(DATA/'chrome-profile');backend=Backend(ROOT,browser)
    atomic_json(DATA/'service_status.json',{'status':'running','pid':os.getpid(),'checked_at':time.time(),'lock_acquired_at':time.time()})
    try:
     while not stop[0]:
      try:state=cycle(ROOT,q,backend)
      except Exception as e:
       state={'status':'needs_login' if isinstance(e,NeedsLogin) else 'blocked','error':str(e)[:200] if isinstance(e,(RuntimeError,ValueError)) else type(e).__name__}
       if type(e).__name__ in ('TargetClosedError','Error'):
        try:browser.close()
        except Exception:browser.context=None
      rows=q.all();cfg=config(ROOT)
      state['authorized_pending']=sum(job_admitted(cfg,j) and j['status'] not in ('complete','tag_complete') for j in rows)
      state.update(pid=os.getpid(),checked_at=time.time(),execution_owner='unattended_worker',counts={s:sum(j['status']==s for j in rows) for s in sorted(set(j['status'] for j in rows))})
      atomic_json(DATA/'status.json',state)
      # Persistent notifications are local and deduplicated across restarts.
      if state['status'] in ('needs_login','blocked'):
       path=DATA/'attention.json';old=json.loads(path.read_text()) if path.exists() else {}
       signature=[state['status'],state.get('error'),state.get('key')]
       if old.get('signature')!=signature or time.time()-old.get('at',0)>=3600:
        atomic_json(path,{'signature':signature,'at':time.time(),'state':state})
        message='请在专用 Chrome 完成 LJ 登录，后台将自动恢复。' if state['status']=='needs_login' else '追投后台正在核对异常并自动退避续跑，详情见素材队列状态。'
        subprocess.run(['osascript','-e','display notification '+json.dumps(message,ensure_ascii=False)+' with title "切片追投自动化"'],capture_output=True,timeout=10)
      if once or stop[0] or (DATA/'reload_requested').exists():
       (DATA/'reload_requested').unlink(missing_ok=True);return
      time.sleep(15)
    finally:browser.close()
    return
  time.sleep(15)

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
