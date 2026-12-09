"""Two bounded phases: Monday preparation, then Monday10:00 delivery."""
import argparse,hashlib,json,os,shutil,subprocess,uuid
from datetime import datetime
from pathlib import Path
from decimal import Decimal
from .core import Store,now,TZ,week_window,Cancelled,RunBusy,ACCOUNTS,RECIPIENT,RECIPIENT_CHAT
from .api import OfficialAPI,collect_uploads,collect_metrics,attach_metrics,QueryError
from .registry import read_registry,match_registry,SOURCE,signature

def top10(rows):return sorted((r for r in rows if r.get('gmv') is not None),key=lambda r:(-Decimal(str(r['gmv'])),-Decimal(str(r['cost'])),r['material_id']))[:10]
def candidate(row,week,provisional=False):return {k:row[k] for k in ('account_id','account','material_id','name','created')}|{'entry_week':week,'provisional_entry':provisional}

def prepare(store,at=None,api_factory=OfficialAPI,builder=None):
 at=at or now()
 if not store.settings()['enabled']:return 'disabled'
 if at.weekday()!=0 or not 9<=at.hour<10:
  store.log('准备任务错过周一09:00—10:00窗口，未查询旧周期');return 'missed'
 start,end=week_window(at);generation=store.settings()['generation']
 with store.run_lock():
  store.check(generation);last=store.read()['last_run'] or {}
  if last.get('week')==start and (last.get('phase') in ('sent','sent_unverified') or (last.get('phase')=='ready' and last.get('generation')==generation and last.get('source_mode')==SOURCE and last.get('source_signature')==signature(store.root))):return 'already_prepared'
  folder=store.root/'reports'/(start+'_'+uuid.uuid4().hex[:8]);folder.mkdir(parents=True)
  store.update_run(week=start,end=end,generation=generation,phase='querying',files=[],error=None,started_at=now().isoformat(),uploads=None,returned=None,missing=None,candidates=None)
  def check():store.check(generation)
  try:
   registry=read_registry(store.root)
   store.update_run(source_mode=SOURCE,source_signature=registry['source_signature'])
   api=api_factory(check,folder);api.prepare();rows=[]
   # Bind names within their registered account and upload date before querying metrics.
   eligible=[e for e in registry['entries'] if e['upload_date']<=end]
   matched,issues=match_registry(api,eligible);issues=registry['issues']+issues
   (folder/'registry_issues.json').write_text(json.dumps(issues,ensure_ascii=False,indent=2))
   store.update_run(registry_issues=issues)
   if any(i['status']!='重复登记' for i in issues):raise QueryError('登记表存在无效、未匹配或重名素材，请核对登记问题清单后重试')
   weekly=[r for r in matched if start<=r['upload_date']<=end]
   for account in ACCOUNTS:
    check();uploads=[r for r in weekly if r['account_id']==account]
    metrics=collect_metrics(api,account,[r['material_id'] for r in uploads],start,end)
    rows+=attach_metrics(uploads,metrics)
   check();ranked=top10(rows)
   if not ranked:
    store.update_run(phase='no_data',error='没有可用于排名的素材数据，不发送正常榜单');return 'no_data'
   allowed={(r['account_id'],r['material_id']) for r in matched}
   pool={r['account_id']+':'+r['material_id']:r for r in store.candidates() if (r['account_id'],r['material_id']) in allowed}
   provisional=any(r.get('gmv') is None for r in rows)
   for r in ranked:pool.setdefault(r['account_id']+':'+r['material_id'],candidate(r,start,provisional))
   history=[]
   for account in ACCOUNTS:
    scoped=[r for r in pool.values() if r['account_id']==account]
    if not scoped:continue
    first=min(r['created'][:10] for r in scoped)
    check();history+=attach_metrics(scoped,collect_metrics(api,account,[r['material_id'] for r in scoped],first,end))
   if not top10(history):raise QueryError('综合候选未返回可排名指标')
   check();store.update_run(phase='rendering',uploads=len(rows),returned=sum(r.get('gmv') is not None for r in rows),missing=sum(r.get('gmv') is None for r in rows),candidates=len(pool))
   if builder is None:
    from .artifacts import build
    builder=build
   files=builder(folder,rows,history,start,end);check()
   # Candidate pool changes only after every API call and artifact has completed.
   store.commit_ready(generation,list(pool.values()),[str(Path(p).relative_to(store.root)) for p in files])
   store.log('查询与报表已完成，等待周一10:00发送');return 'ready'
  except Cancelled:
   store.update_run(phase='cancelled',error='开关状态变化，任务已取消');return 'cancelled'
  except Exception as exc:
   message=str(exc) if isinstance(exc,(QueryError,ValueError)) else type(exc).__name__
   store.update_run(phase='failed',error=message);store.log('准备失败：'+message);raise

def cli(args,cwd):
 executable=shutil.which('lark-cli')
 if not executable:raise RuntimeError('未找到lark-cli')
 env=dict(os.environ,LARKSUITE_CLI_NO_UPDATE_NOTIFIER='1',LARKSUITE_CLI_NO_SKILLS_NOTIFIER='1')
 r=subprocess.run([executable]+args,cwd=cwd,env=env,capture_output=True,text=True,timeout=120)
 try:v=json.loads(r.stdout if not r.returncode else r.stderr)
 except ValueError:raise RuntimeError('飞书CLI响应异常') from None
 if r.returncode or not v.get('ok'):
  e=v.get('error',{});raise RuntimeError('飞书错误：'+str(e.get('subtype',e.get('type','unknown'))))
 return v.get('data',{})

def send_file(path,key):
 flag='--image' if path.suffix=='.png' else '--file'
 data=cli(['im','+messages-send','--as','user','--user-id',RECIPIENT,flag,'./'+path.name,'--idempotency-key',key],path.parent)
 mid=data.get('message_id')
 if not mid:raise RuntimeError('飞书未返回message_id，需人工核验，不能自动重发')
 return {'message_id':mid,'chat_id':data.get('chat_id'),'verified':False}

def readback(mid,path):
 try:
  data=cli(['im','+messages-mget','--as','user','--message-ids',mid,'--no-reactions'],path.parent)
  rows=[r for r in data.get('messages',[]) if r.get('message_id')==mid]
  if len(rows)!=1:return False
  row=rows[0]
  return row.get('chat_id',RECIPIENT_CHAT)==RECIPIENT_CHAT and row.get('msg_type',row.get('message_type'))==('image' if path.suffix=='.png' else 'file')
 except Exception:return False

def deliver(store,at=None,sender=None,clock=None):
 clock=clock or ((lambda:at) if at else now);at=clock()
 if not store.settings()['enabled']:return 'disabled'
 start,end=week_window(at)
 # No automatic late/catch-up delivery. A small execution window accommodates dispatch latency.
 with store.run_lock():
  last=store.read()['last_run'] or {};generation=last.get('generation')
  if last.get('week')==start and last.get('phase') in ('sent','sent_unverified'):return 'already_sent'
  if at.weekday()!=0 or at.hour!=10 or at.minute>0:
   if last.get('week')==start and last.get('phase')=='ready':store.update_run(phase='missed',error='错过周一10:00发布窗口，未补发')
   store.log('发布触发已超过时间窗口，跳过补发');return 'missed'
  if last.get('week')!=start or last.get('phase') not in ('ready','sending','sent','sent_unverified','send_failed'):
   store.log('本周报表未准备就绪，未发送');return 'not_ready'
  try:
   if last.get('source_mode')!=SOURCE or last.get('source_signature')!=signature(store.root):raise ValueError()
  except (ValueError,OSError):
   store.log('报表不是当前飞书登记名单生成，未发送');return 'not_ready'
  try:store.check(generation)
  except Cancelled:store.update_run(phase='cancelled',error='开关已变更，本轮发送取消');return 'cancelled'
  if not last.get('files'):raise RuntimeError('准备结果没有文件')
  store.update_run(phase='sending');all_verified=True
  try:
   for relative in last['files']:
    store.check(generation)
    current=clock()
    if current.date()!=at.date() or current.hour!=10 or current.minute!=0:
     store.update_run(phase='missed',error='发送已超过10:00时间窗口，剩余文件未发送；已有回执保留');return 'missed'
    path=(store.root/relative).resolve()
    if store.root.resolve() not in path.parents or not path.is_file():raise RuntimeError('报表文件不可用')
    kind=path.name;key=hashlib.sha256((start+':'+RECIPIENT+':'+kind).encode()).hexdigest()[:40]
    receipt=store.receipts().get(key,{})
    if not receipt.get('message_id'):
     if receipt.get('attempted'):raise RuntimeError('此文件有未确认发送尝试，需人工核验后处理，未重发')
     store.receipt(key,{'attempted':True,'week':start,'file':relative,'attempted_at':now().isoformat()})
     try:
      store.check(generation)
     except Cancelled:
      store.receipt(key,{'attempted':False,'cancelled_before_submission':True})
      raise
     handoff=clock()
     if handoff.date()!=at.date() or handoff.hour!=10 or handoff.minute!=0:
      store.receipt(key,{'attempted':False,'expired_before_submission':True})
      store.update_run(phase='missed',error='已超过10:00窗口，未提交该文件');return 'missed'
     receipt=(sender or send_file)(path,key)
     if not receipt.get('message_id'):raise RuntimeError('发送缺少消息ID')
     store.receipt(key,dict(receipt,sent_at=now().isoformat()))
    if receipt.get('chat_id') and receipt['chat_id']!=RECIPIENT_CHAT:raise RuntimeError('飞书返回会话不一致，消息ID已保存，需人工核验')
    # Receipt is durable before independent readback; lack of read scope never resends.
    verified=receipt.get('verified',False) or (False if sender else readback(receipt['message_id'],path))
    store.receipt(key,{'verified':verified});all_verified=all_verified and verified
   phase='sent' if all_verified else 'sent_unverified';store.update_run(phase=phase,error=None)
   store.log('本周文件已取得发送回执'+('，回读已通过' if all_verified else '；消息回读未完成'))
   return phase
  except Cancelled:store.update_run(phase='cancelled',error='发送过程中关闭，未发送文件已取消');return 'cancelled'
  except Exception as exc:
   store.update_run(phase='send_failed',error=str(exc));store.log('发送未完成，保留已有回执，禁止盲目重发');raise

def main():
 p=argparse.ArgumentParser();p.add_argument('phase',choices=['prepare','deliver']);p.add_argument('--state',type=Path,default=None);a=p.parse_args();store=Store(a.state) if a.state else Store()
 try:print((prepare if a.phase=='prepare' else deliver)(store))
 except RunBusy:print('已有任务运行，跳过重复启动')
if __name__=='__main__':main()
