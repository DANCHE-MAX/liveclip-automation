from .commerce_overview import read as commerce_overview, apply_leaders, SCOPE
from .registry import report_allowed
from .product_control import read as product_control
from .account_products import read as account_products
"""Read-only home adapters. Never infer today's sales from historical reports."""
from datetime import datetime,timedelta
from decimal import Decimal,InvalidOperation
from pathlib import Path
from urllib.parse import quote
import json,re,math
from .core import ACCOUNTS,TZ,ROOT,now

def load(path):
 try:return json.loads(Path(path).read_text())
 except (OSError,ValueError,TypeError):return None

def kpis(path,at):
 result={'date':at.date().isoformat(),'accounts':list(ACCOUNTS),'gmv':None,'spend':None,'top_sales_product':None,'top_spend_product':None,'observed_at':None,'product_scope':None,'product_observed_at':None,'product_state':'pending','status':'pending','source':None,'note':'等待首轮当日千川报表'}
 data=load(path)
 if not isinstance(data,dict):return result
 if data.get('date')!=result['date']:return dict(result,status='stale',note='缓存不是今日数据，未展示历史数值')
 if not isinstance(data.get('accounts'),list) or not all(isinstance(a,str) for a in data['accounts']) or sorted(data['accounts'])!=sorted(ACCOUNTS):return dict(result,status='scope_mismatch',note='缓存账号范围未通过校验')
 try:
  observed=datetime.fromisoformat(data['observed_at'])
  if observed.tzinfo is None:raise ValueError()
  observed=observed.astimezone(TZ)
  if observed.date()!=at.date() or observed>at+timedelta(minutes=5):raise ValueError()
  if not isinstance(data.get('source'),str) or not data['source'].strip():raise ValueError()
 except (KeyError,TypeError,ValueError):return dict(result,status='stale',note='数据更新时间不可核验或已超过30分钟')
 def number(x):
  try:
   if x is None or isinstance(x,bool):return None
   n=Decimal(str(x));return float(n) if n.is_finite() and n>=0 and math.isfinite(float(n)) else None
  except (ValueError,InvalidOperation):return None
 account_fresh=at-observed<=timedelta(minutes=30)
 for key in ('gmv','spend'):result[key]=number(data.get(key)) if account_fresh else None
 product_scope=data.get('product_accounts')==['1822285412789258'] and data.get('product_scope')=='lj-推商品 · 商品推广'
 try:
  product_observed=datetime.fromisoformat(data.get('product_observed_at') or data['observed_at'])
  if product_observed.tzinfo is None or product_observed.astimezone(TZ).date()!=at.date() or product_observed>at+timedelta(minutes=5) or at-product_observed>timedelta(minutes=90):raise ValueError()
 except (KeyError,TypeError,ValueError):product_scope=False
 if product_scope:result.update(product_scope=data['product_scope'],product_observed_at=product_observed.isoformat(),product_state='cached' if data.get('product_state')=='cached' or at-product_observed>timedelta(minutes=30) else 'ready')
 for key,metric in [('top_sales_product','gmv'),('top_spend_product','spend')]:
  p=data.get(key)
  if product_scope and isinstance(p,dict) and isinstance(p.get('name'),str) and p['name'].strip() and number(p.get(metric)) is not None:
   result[key]={'name':p['name'],metric:number(p[metric]),'id':str(p.get('id',''))}
 result.update(observed_at=observed.isoformat(),source=data['source'])
 complete=result['product_state']!='cached' and all(result[k] is not None for k in ('gmv','spend','top_sales_product','top_spend_product'))
 notes=data.get('notes')
 safe_notes=[n for n in notes if isinstance(n,str)][:6] if isinstance(notes,list) else []
 if not account_fresh:safe_notes.insert(0,'账户汇总已超过30分钟，金额待更新')
 result.update(status='ready' if complete else 'stale' if not account_fresh and result['top_sales_product'] is None and result['top_spend_product'] is None else 'partial',note='千川归因口径，非去重店铺GMV' if complete else '；'.join(safe_notes) or '部分字段尚未取得可核验数据')
 return result

def next_occurrence(rule,at):
 try:
  if not isinstance(rule,str):return None
  text=rule.split('RRULE:')[-1].strip();parts=dict(x.split('=',1) for x in text.split(';') if '=' in x)
  if set(parts)-{'FREQ','INTERVAL','BYHOUR','BYMINUTE','BYSECOND','BYDAY'}:return None
  freq=parts.get('FREQ')
  if freq not in ('DAILY','WEEKLY','HOURLY','MINUTELY') or parts.get('INTERVAL','1')!='1':return None
  hours=[int(x) for x in parts.get('BYHOUR','').split(',') if x] or (list(range(24)) if freq in ('HOURLY','MINUTELY') else [])
  minutes=[int(x) for x in parts.get('BYMINUTE','').split(',') if x] or (list(range(60)) if freq=='MINUTELY' else [0])
  seconds=[int(x) for x in parts.get('BYSECOND','0').split(',')]
  if not hours or any(not 0<=h<24 for h in hours) or any(not 0<=m<60 for m in minutes) or any(not 0<=s<60 for s in seconds):return None
  weekdays={'MO':0,'TU':1,'WE':2,'TH':3,'FR':4,'SA':5,'SU':6}
  days={weekdays[d] for d in parts.get('BYDAY','').split(',') if d}
  if freq=='WEEKLY' and not days:return None
  possibilities=[]
  for offset in range(8):
   date=at.date()+timedelta(days=offset)
   if days and date.weekday() not in days:continue
   for h in hours:
    for m in minutes:
     for s in seconds:
      candidate=datetime(date.year,date.month,date.day,h,m,s,tzinfo=TZ)
      if candidate>at:possibilities.append(candidate)
  return min(possibilities).isoformat() if possibilities else None
 except (ValueError,KeyError,TypeError):return None

def automations(folder,at,weekly_enabled):
 result=[]
 for file in sorted(Path(folder).glob('*/automation.toml')):
  try:
   data={}
   for line in file.read_text().splitlines():
    m=re.match(r'^(id|name|status|rrule)\s*=\s*(".*")\s*$',line)
    if m:data[m[1]]=json.loads(m[2])
   if not all(k in data for k in ('id','name','status','rrule')):continue
   # Retired daily workflow; the hourly acquisition and delivery tasks replace it.
   if data['id']=='automation-2':continue
   enabled=data['status']=='ACTIVE';reason='原有Codex调度已启用' if enabled else '原有调度已暂停'
   if data['id'] in ('automation-6','automation-7') and not weekly_enabled:enabled=False;reason='周报开关关闭，调度不会查询或发送'
   result.append({'id':data['id'],'name':data['name'],'status':'enabled' if enabled else 'paused','status_label':'已启用' if enabled else '已暂停','next_run':next_occurrence(data['rrule'],at) if enabled else None,'detail':reason,'source':'本机调度配置','runtime_status':'未核验实际执行'})
  except (OSError,ValueError,TypeError):continue
 return result

def build(store,project=ROOT,automation_root=None,at=None):
 at=(at or now()).astimezone(TZ);project=Path(project);auto=automation_root or Path.home()/'.codex/automations'
 data=store.read();settings=data['settings'];run=data.get('last_run') or data.get('archive') or {}
 if run.get('phase') in ('querying','rendering','sending') and not store.worker_active():run=dict(run,phase='interrupted',error='上次周报进程已退出，未取得完成结果')
 tasks=automations(auto,at,settings['enabled']);tracking=load(project/'outputs/clip_tracking/ledger.json');control=load(project/'outputs/control_state.json')
 summary=tracking.get('summary',{}) if isinstance(tracking,dict) else {};last=summary.get('latest_run') or {}
 status_names={'blocked':'已阻断','partial':'部分完成','failed':'失败','complete':'已完成','success':'成功','running':'进行中','deferred':'等待续采'}
 def date_label(value):
  try:return datetime.fromisoformat(value).astimezone(TZ).strftime('%Y-%m-%d %H:%M')
  except (TypeError,ValueError):return '待核验'
 last_status=status_names.get(last.get('status'),'待核验')
 tracking_data={'connected':bool(tracking),'clips':summary.get('clips'),'uploaded_clips':summary.get('uploaded_clips'),'successful_clip_days':summary.get('successful_clip_days'),'last_status':last.get('status'),'observed_at':last.get('finished_at'),'exported_at':tracking.get('exported_at') if isinstance(tracking,dict) else None}
 monitors=[t for t in tasks if any(x in t['name'] for x in ('监测','商品卡','三端口'))]
 delivery_tasks=[t for t in tasks if '飞书' in t['name'] and '发送' in t['name']]
 report_files=[]
 for relative in run.get('files',[]):
  path=(store.root/relative).resolve()
  if report_allowed(store,path):report_files.append({'name':path.name,'url':'/files/'+quote(relative),'period':(run.get('week') or '')+' — '+(run.get('end') or '')})
 phase={'historical':'已有历史报表','ready':'等待发送','querying':'正在查询','rendering':'生成中','sending':'正在发送','no_data':'暂无可排名数据','interrupted':'上次进程已中断','failed':'最近准备失败','send_failed':'最近发送未完成','sent':'已发送并核验','sent_unverified':'发送回执待核验','cancelled':'任务已取消','missed':'错过发布窗口'}.get(run.get('phase'),'尚未运行')
 modules=[
  {'id':'weekly','name':'素材周报','description':'每周素材排名与历史优胜素材','status':'已开启' if settings['enabled'] else '已暂停','href':'/materials/weekly','facts':[phase,'综合候选池 '+str(len(data['candidates']))+' 条','每周一09:00准备，10:00目标发送'],'detail':'进入已完成的素材周报控制页，可查看报表、日志和操作周报开关。'},
  {'id':'monitor','name':'千川监测','description':'消耗、成交与异常观察','status':'查看投放明细','href':'/qianchuan/monitor','facts':['已发现 '+str(len(monitors))+' 项相关调度','本次首页不改变任何广告状态','当日经营指标：官方报表低频采集'],'tasks':monitors,'detail':'目前汇总现有只读监测的调度配置。配置已启用不等于当前进程正在运行；业务报表和统一开关将在后续接入。'},
  {'id':'delivery','name':'飞书交付','description':'交付任务与发送回执','status':'配置已接入' if control else '待接入','facts':['已发现 '+str(len(delivery_tasks))+' 项交付调度','原流程开关：'+({'running':'允许运行','paused':'已暂停'}.get(control.get('status'),'待核验') if isinstance(control,dict) else '待核验'),'发送回执保留在各任务原始台账'],'tasks':delivery_tasks,'detail':'此入口展示已有交付流程配置，不会启动发送。“允许运行”只表示开关配置，实际运行与送达结果仍需读取各任务回执。'},
  {'id':'tracking','name':'效果追踪','description':'素材去向与投放表现回查','status':'已接入采集记录' if tracking else '待接入','facts':['已记录切片：'+str(summary.get('clips','待核验'))+' 条','最近采集状态：'+last_status,'记录时间：'+date_label(last.get('finished_at'))],'snapshot':tracking_data,'detail':'展示最近一次采集记录及时间，并非实时探测。过往的采集状态不用于推断当前是否正常；这些数值不作为今日经营指标。'}]
 alerts=[]
 if run.get('error'):alerts.append({'level':'warning','title':'素材周报最近记录','detail':str(run['error'])})
 if last.get('status') in ('blocked','partial','failed'):alerts.append({'level':'history','title':'最近效果采集记录待复核','detail':'采集状态：'+last_status+' · '+date_label(last.get('finished_at'))+'；此为采集记录，非实时探测'})
 metric=commerce_overview(at)
 controls=product_control(at);rankings=account_products(at)
 apply_leaders(metric,at)
 collection=metric['collection']
 if metric['status']!='ready':alerts.insert(0,{'level':'info','title':'当日经营数据待核验','detail':metric['note']})
 return {'date':at.date().isoformat(),'generated_at':at.isoformat(),'scope':SCOPE,'kpis':metric,'product_control':controls,'account_products':rankings,'collection':collection,'modules':modules,'tasks':tasks,'alerts':alerts,'outputs':report_files,'weekly_enabled':settings['enabled'],'totals':{'tasks':len(tasks),'enabled':sum(t['status']=='enabled' for t in tasks),'paused':sum(t['status']=='paused' for t in tasks),'alerts':len(alerts)}}
