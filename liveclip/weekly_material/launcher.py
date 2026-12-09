"""Start a detached local control panel, or reuse the running one."""
import json,os,subprocess,sys,urllib.request,webbrowser
from .core import ROOT,Store
URL='http://127.0.0.1:8767'
def running():
 try:
  with urllib.request.urlopen(URL+'/api/state',timeout=2) as r:v=json.load(r)
  return isinstance(v.get('enabled'),bool) and 'candidate_count' in v
 except Exception:return False

def main():
 runtime=ROOT/'.weekly-material-venv/bin/python'
 if not runtime.exists():
  subprocess.run([sys.executable,'-m','venv',str(runtime.parent.parent)],check=True)
  subprocess.run([str(runtime),'-m','pip','install','-r',str(ROOT/'config/weekly_material_requirements.txt')],check=True)
 if not running():
  store=Store();log=(store.root/'server.log').open('a')
  process=subprocess.Popen([str(runtime),'-m','liveclip.weekly_material.server'],cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True);log.close()
  (store.root/'server.pid').write_text(str(process.pid))
  import time
  for _ in range(40):
   if running():break
   if process.poll() is not None:raise RuntimeError('本机服务启动失败，请查看data/weekly_material/server.log')
   time.sleep(.15)
  else:raise RuntimeError('本机服务尚未就绪，请查看日志')
 print('打开控制台：'+URL);webbrowser.open(URL)
if __name__=='__main__':main()
