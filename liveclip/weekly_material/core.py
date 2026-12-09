from contextlib import contextmanager
from datetime import datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import fcntl,json,os,uuid

TZ=ZoneInfo('Asia/Shanghai')
ROOT=Path(__file__).resolve().parents[2]
DEFAULT_STATE=ROOT/'data/weekly_material'
ACCOUNTS={'1799551556946955':'直播账号','1822285412789258':'lj-推商品'}
RECIPIENT='ou_a30dcfb11eb56b85bdcd264cce7f59f6'
RECIPIENT_CHAT='oc_eb4f73a5399e959e0aa434a96d46d34c'
class Cancelled(RuntimeError):pass
class RunBusy(RuntimeError):pass

def now():return datetime.now(TZ)
def week_window(at):
 monday=at.astimezone(TZ).date()-timedelta(days=at.astimezone(TZ).weekday())
 return (monday-timedelta(days=7)).isoformat(),(monday-timedelta(days=1)).isoformat()
def next_run(at):
 at=at.astimezone(TZ);monday=at.date()+timedelta(days=(-at.weekday())%7)
 result=datetime.combine(monday,datetime.min.time(),TZ).replace(hour=9)
 return result if result>at else result+timedelta(days=7)

class Store:
 def __init__(self,root=DEFAULT_STATE):
  self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True);self.path=self.root/'state.json'
 def _default(self):return {'settings':{'enabled':False,'generation':0},'candidates':{},'receipts':{},'last_run':None,'logs':[],'scheduler':None}
 @contextmanager
 def edit(self):
  with (self.root/'state.lock').open('a') as f:
   fcntl.flock(f,fcntl.LOCK_EX)
   try:
    data=json.loads(self.path.read_text()) if self.path.exists() else self._default()
    yield data
    temp=self.path.with_name('state.'+uuid.uuid4().hex+'.tmp')
    with temp.open('w') as w:json.dump(data,w,ensure_ascii=False,indent=2);w.flush();os.fsync(w.fileno())
    temp.replace(self.path)
   finally:fcntl.flock(f,fcntl.LOCK_UN)
 def read(self):
  with self.edit() as d:return json.loads(json.dumps(d))
 def settings(self):return self.read()['settings']
 def toggle(self,enabled):
  if type(enabled)!=bool:raise ValueError('enabled必须为布尔值')
  with self.edit() as d:
   s=d['settings']
   if s['enabled']!=enabled:s.update(enabled=enabled,generation=s['generation']+1,changed_at=now().isoformat())
  self.log('已开启每周自动任务' if enabled else '已关闭；未发送任务将在安全边界取消')
  return self.settings()
 def check(self,generation):
  s=self.settings()
  if not s['enabled'] or s['generation']!=generation:raise Cancelled('开关已关闭或任务版本已变化')
 def log(self,message):
  with self.edit() as d:d['logs']=(d['logs']+[{'time':now().isoformat(),'message':message}])[-100:]
 def update_run(self,**values):
  with self.edit() as d:d['last_run']=dict(d['last_run'] or {},**values,updated_at=now().isoformat())
 def candidates(self):return list(self.read()['candidates'].values())
 def add_candidates(self,rows):
  with self.edit() as d:
   for row in rows:d['candidates'][row['account_id']+':'+row['material_id']]=dict(row)
 def commit_ready(self,generation,pool,files):
  with self.edit() as d:
   if not d['settings']['enabled'] or d['settings']['generation']!=generation:raise Cancelled('开关已变化，报表准备取消')
   d['candidates']={r['account_id']+':'+r['material_id']:dict(r) for r in pool}
   d['last_run'].update(phase='ready',files=files,error=None,updated_at=now().isoformat())
 def receipts(self):return self.read()['receipts']
 def receipt(self,key,value):
  with self.edit() as d:
   old=d['receipts'].get(key,{})
   if old.get('message_id') and value.get('message_id') and old['message_id']!=value['message_id']:raise ValueError('拒绝覆盖已发送消息ID')
   d['receipts'][key]=dict(old,**value)
 @contextmanager
 def run_lock(self):
  with (self.root/'worker.lock').open('a') as f:
   try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
   except BlockingIOError:raise RunBusy('已有任务正在运行') from None
   try:yield
   finally:fcntl.flock(f,fcntl.LOCK_UN)
 def worker_active(self):
  try:
   with self.run_lock():return False
  except RunBusy:return True
