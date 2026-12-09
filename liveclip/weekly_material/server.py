from .registry import report_allowed
from .schedule import is_open, next_open
"""Loopback-only HTML control panel. No advertising or sending endpoints."""
import argparse,importlib.util,json,mimetypes,secrets,shutil
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote,urlsplit,quote
from .core import Store,now,next_run,ACCOUNTS

WEB=Path(__file__).parent/'web/index.html'
HOME=Path(__file__).parent/'web/workbench.html'
MONITOR=Path(__file__).parent/'web/monitor.html'
PHASES={'querying':'正在查询','rendering':'正在生成报表','ready':'等待10:00发送','sending':'正在发送','sent':'已发送并核验','sent_unverified':'已发送 · 回读待核验','failed':'准备失败','send_failed':'发送未完成','cancelled':'已取消','missed':'错过发布窗口','no_data':'暂无可排名数据','historical':'历史报表'}

def view(store):
 data=store.read();s=data['settings'];run=data.get('last_run') or data.get('archive') or {}
 active=store.worker_active()
 phase=run.get('phase')
 interrupted=not active and phase in ('querying','rendering','sending')
 if interrupted:run=dict(run,phase='interrupted',error='上次进程已退出，状态未完成；请核查日志和回执')
 files=[]
 for relative in run.get('files',[]):
  path=(store.root/relative).resolve()
  if report_allowed(store,path):files.append({'name':path.name,'url':'/files/'+quote(relative),'image':path.suffix=='.png'})
 return {'enabled':s['enabled'],'generation':s['generation'],'changed_at':s.get('changed_at'),'worker_active':active,
         'next_run':next_run(now()).isoformat() if s['enabled'] else None,'scheduler':data.get('scheduler'),
         'collection_schedule':{'timezone':'Asia/Shanghai','window':'周日19:00至周一12:00','open':is_open(),'next_open':next_open().isoformat()},
         'accounts':list(ACCOUNTS.values()),'recipient':'邵鹏辉 · 抖音运营部（公司账号）',
         'candidate_count':len(data['candidates']),'run':run,'phase_label':PHASES.get(run.get('phase'),'进程已中断' if interrupted else '尚未运行'),
         'files':files,'logs':data['logs'][-30:],'cli_available':shutil.which('lark-cli') is not None,
         'dependencies_ready':all(importlib.util.find_spec(x) is not None for x in ('PIL','openpyxl'))}

class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def allowed_host(self):return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}')
 def send(self,status,body,mime='application/json; charset=utf-8'):
  if isinstance(body,(dict,list)):body=json.dumps(body,ensure_ascii=False).encode()
  if isinstance(body,str):body=body.encode()
  self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('X-Frame-Options','DENY');self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; connect-src 'self'");self.end_headers();self.wfile.write(body)
 def do_GET(self):
  if not self.allowed_host():return self.send(403,{'error':'仅限本机访问'})
  path=urlsplit(self.path).path
  if path=='/':return self.send(200,HOME.read_text(),'text/html; charset=utf-8')
  if path in ('/materials/weekly','/materials/weekly/'):return self.send(200,WEB.read_text().replace('__CONTROL_TOKEN__',self.server.control_token),'text/html; charset=utf-8')
  if path in ('/qianchuan/monitor','/qianchuan/monitor/'):return self.send(200,MONITOR.read_text(),'text/html; charset=utf-8')
  if path=='/api/qianchuan/monitor':
   from .monitor import build
   return self.send(200,build(self.server.store))
  if path=='/api/state':return self.send(200,view(self.server.store))
  if path=='/api/workbench':
   from .workbench import build
   return self.send(200,build(self.server.store))
  if path.startswith('/files/'):
   relative=unquote(path[len('/files/'):]);file=(self.server.store.root/relative).resolve();reports=(self.server.store.root/'reports').resolve()
   if not report_allowed(self.server.store,file) or file.suffix not in ('.png','.xlsx','.json','.csv'):return self.send(404,{'error':'文件不存在'})
   return self.send(200,file.read_bytes(),mimetypes.guess_type(file.name)[0] or 'application/octet-stream')
  return self.send(404,{'error':'不存在的地址'})
 def do_POST(self):
  origin=self.headers.get('Origin');expected=('http://'+self.headers.get('Host',''))
  if not self.allowed_host() or (origin and origin!=expected) or not secrets.compare_digest(self.headers.get('X-Control-Token',''),self.server.control_token):return self.send(403,{'error':'请求来源无效，请从本机控制页面操作'})
  if urlsplit(self.path).path!='/api/enabled':return self.send(404,{'error':'不存在的操作'})
  try:
   length=int(self.headers.get('Content-Length','0'))
   if not 0<length<4096 or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError()
   data=json.loads(self.rfile.read(length))
   if not isinstance(data,dict) or set(data)!={'enabled'} or type(data['enabled'])!=bool:raise ValueError()
   self.server.store.toggle(data['enabled'])
  except (ValueError,TypeError):return self.send(400,{'error':'开关参数无效'})
  return self.send(200,view(self.server.store))

def make_server(store,port=8767):
 server=ThreadingHTTPServer(('127.0.0.1',port),Handler);server.daemon_threads=True;server.store=store;server.control_token=secrets.token_urlsafe(32);return server

def main():
 p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8767);p.add_argument('--state',type=Path);p.add_argument('--open',action='store_true');a=p.parse_args();store=Store(a.state) if a.state else Store()
 import threading
 stop=threading.Event()
 from .monitor_collector import background as monitor_background
 server=make_server(store,a.port);monitor_background(store,stop);url=f'http://127.0.0.1:{server.server_port}'
 print('千川素材周报控制台：'+url,flush=True)
 if a.open:
  import webbrowser
  webbrowser.open(url)
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:stop.set();server.server_close()
if __name__=='__main__':main()
