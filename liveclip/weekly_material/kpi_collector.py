from .schedule import is_open, next_open
"""Today's GET-only Qianchuan snapshot. Shared pacing; no business mutations."""
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
import argparse,fcntl,json,os,threading,time,uuid
from .core import ACCOUNTS,Store,now,TZ
from .api import OfficialAPI,REPORT,ACCOUNT_REPORT,pages,QueryError

GMV='total_pay_order_gmv_include_coupon_for_roi2'
SCENES=(('live','OVERALL_ROI_LIVE_AWEME','stat_cost',None),
        ('product','OVERALL_ROI_PRODUCT_PROJECT','stat_cost_for_roi2','OVERALL_ROI_PRODUCT_PRODUCT'),
        ('site','SITE_PROMOTION_PRODUCT_AD','stat_cost','SITE_PROMOTION_PRODUCT_PRODUCT'))

def number(value):
 if value is None or isinstance(value,bool):raise ValueError('金额字段缺失')
 n=Decimal(str(value))
 if not n.is_finite() or n<0:raise ValueError('金额字段无效')
 return n

def parse_rows(rows,cost):
 if not rows:return None
 if len(rows)!=1:raise ValueError('汇总行不唯一')
 m=rows[0]['metrics']
 return dict(gmv=number(m[GMV]['Value']),spend=number(m[cost]['Value']))

def summarize(groups,at):
 expected={(a,s[0]) for a in ACCOUNTS for s in SCENES};seen=set();totals={'gmv':Decimal(0),'spend':Decimal(0)};products={};complete=True;product_complete=True;notes=[]
 for g in groups:
  key=(g['account'],g['scene'])
  if key not in expected or key in seen:raise ValueError('账户或报表范围重复/无效')
  seen.add(key)
  if g.get('gmv') is None or g.get('spend') is None:
   complete=False;product_complete=False;notes.append(ACCOUNTS[g['account']]+' · '+g['scene']+' 数据未核验');continue
  values={k:number(g[k]) for k in totals}
  for k in totals:totals[k]+=values[k]
  rows=g.get('products')
  if g['scene']=='live':
   if any(values.values()):product_complete=False;notes.append('直播归因尚无可核验的商品拆分')
   continue
  if rows is None:product_complete=False;continue
  sums={k:Decimal(0) for k in totals};ids=set()
  for row in rows:
   pid=row['id'];name=row['name']
   if not isinstance(pid,str) or not pid.isdigit() or not isinstance(name,str) or not name.strip() or pid in ids:raise ValueError('商品标识缺失或重复')
   ids.add(pid);p=products.setdefault(pid,dict(id=pid,name=name,gmv=Decimal(0),spend=Decimal(0)))
   for k in totals:
    value=number(row[k]);p[k]+=value;sums[k]+=value
  if sums!=values:product_complete=False;notes.append('商品拆分与汇总金额未对齐')
 complete=complete and seen==expected
 result=dict(date=at.date().isoformat(),accounts=list(ACCOUNTS),observed_at=at.isoformat(),source='千川官方全域报表 · 两账号直播/商品推广归因合计',gmv=float(totals['gmv']) if complete else None,spend=float(totals['spend']) if complete else None,top_sales_product=None,top_spend_product=None,notes=sorted(set(notes)),coverage=[dict(account=g['account'],scene=g['scene'],gmv=float(number(g['gmv'])) if g.get('gmv') is not None else None,spend=float(number(g['spend'])) if g.get('spend') is not None else None) for g in groups])
 if complete and product_complete and products:
  for key,metric in [('top_sales_product','gmv'),('top_spend_product','spend')]:
   p=sorted(products.values(),key=lambda p:(-p[metric],p['id']))[0]
   result[key]=dict(id=p['id'],name=p['name'],**{metric:float(p[metric])})
 result['query_failures']=sum(bool(g.get('error')) for g in groups)
 for entry,g in zip(result['coverage'],groups):
  if g.get('error'):entry['error']=g['error']
 if result['query_failures']:result['notes'].append('部分千川查询失败，详见取数状态')
 if not complete:result['notes'].append('两账号报表覆盖不完整，合计保持未知')
 return result

def save(path,value):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
 with temp.open('w') as f:json.dump(value,f,ensure_ascii=False,allow_nan=False,indent=2);f.flush();os.fsync(f.fileno())
 temp.replace(path)

@contextmanager
def run_lock(root):
 with (root/'kpi.lock').open('a') as f:
  try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:raise RuntimeError('已有当日数据采集正在运行') from None
  try:yield
  finally:fcntl.flock(f,fcntl.LOCK_UN)

def collect(api,at,check):
 groups=[];day=at.date().isoformat()
 for account in ACCOUNTS:
  for scene,topic,cost,product_topic in SCENES:
   check();g=dict(account=account,scene=scene,gmv=None,spend=None,products=None);groups.append(g)
   q=dict(advertiser_id=account,start_time=day+' 00:00:00',end_time=day+' 23:59:59',data_topic=topic,dimensions=[],metrics=[cost,GMV],filters=[],order_by=[],page_size=100)
   try:
    values=parse_rows(list(pages(api,REPORT,q,'rows')),cost)
    if values is None and product_topic:
     verification=parse_rows(list(pages(api,REPORT,dict(q,data_topic=product_topic),'rows')),cost)
     if verification is not None and not any(verification.values()):values=verification
    if values is None:continue
    g.update(values)
    if not product_topic:continue
    # An explicitly returned zero aggregate proves that this scene cannot win.
    if not any(values.values()):g['products']=[];continue
    rows=list(pages(api,REPORT,dict(q,data_topic=product_topic,dimensions=['qianchuan_product_id','qianchuan_product_name']),'rows'))
    g['products']=[dict(id=str(r['dimensions']['qianchuan_product_id']['Value']),name=r['dimensions']['qianchuan_product_name']['ValueStr'],gmv=number(r['metrics'][GMV]['Value']),spend=number(r['metrics'][cost]['Value'])) for r in rows]
   except (QueryError,ValueError,KeyError,TypeError) as exc:g['error']=type(exc).__name__
 return summarize(groups,at)

def collect_account_totals(api,at,check):
 coverage=[];total={'gmv':Decimal(0),'spend':Decimal(0)};failures=0;day=at.date().isoformat()
 for account in ACCOUNTS:
  for scene in ('OVERALL_PROJECT','UNI_PROJECT'):
   check();entry=dict(account=account,scene=scene,gmv=None,spend=None)
   q=dict(advertiser_id=account,start_time=day+' 00:00:00',end_time=day+' 23:59:59',adlab_scene=scene,marketing_goal='ALL',order_platform='QIANCHUAN',fields=['stat_cost_for_roi2',GMV])
   try:
    v=api.get(ACCOUNT_REPORT,q)
    if v.get('code')!=0:
     entry['error']='API code='+str(v.get('code'));failures+=1
    else:
     data=v['data'];values=dict(gmv=number(data[GMV]),spend=number(data['stat_cost_for_roi2']))
     for k in total:total[k]+=values[k];entry[k]=float(values[k])
   except (QueryError,ValueError,KeyError,TypeError,ArithmeticError) as exc:
    failures+=1;entry['error']=type(exc).__name__
   coverage.append(entry)
 complete=all(c['gmv'] is not None and c['spend'] is not None for c in coverage)
 return dict(date=day,accounts=list(ACCOUNTS),observed_at=at.isoformat(),source='千川官方账户汇总 · 直播及商品推广 · 乘方/全域计划',gmv=float(total['gmv']) if complete else None,spend=float(total['spend']) if complete else None,top_sales_product=None,top_spend_product=None,coverage=coverage,query_failures=failures,requests_expected=4,notes=['lj-推商品的商品排名正在读取'] if complete else ['两账号账户汇总尚未完整核验，合计保持未知'])

def sorted_product_head(api,q,metric):
 """One atomic, platform-sorted page; catalog size is not compared across metrics."""
 v=api.get(REPORT,dict(q,dimensions=['qianchuan_product_id'],order_by=[{'field':metric,'type':2}],page=1,page_size=10))
 if v.get('code')!=0:raise QueryError('商品排序查询失败 code='+str(v.get('code')))
 try:
  data=v['data'];info=data['page_info'];rows=data['rows'];total=info['total_number'];total_pages=info['total_page']
  if type(total)!=int or total<1 or type(total_pages)!=int or total_pages<1 or info['page']!=1 or not isinstance(rows,list) or len(rows)!=min(10,total):raise ValueError()
  values=[];seen=set()
  for r in rows:
   pid=str(r['dimensions']['qianchuan_product_id']['Value']);value=number(r['metrics'][metric]['Value'])
   if not pid.isdigit() or pid in seen:raise ValueError()
   seen.add(pid);values.append((pid,value))
  if any(a[1]<b[1] for a,b in zip(values,values[1:])):raise ValueError()
  return dict(id=values[0][0],value=float(values[0][1]),catalog_total=total)
 except (KeyError,TypeError,ValueError,ArithmeticError):raise QueryError('排序响应不完整、重复或未按降序返回') from None

def single_scene_rankings(api,at,check,scene):
 account='1822285412789258';day=at.date().isoformat();topic='OVERALL_ROI_PRODUCT_PRODUCT' if scene=='OVERALL_PROJECT' else 'SITE_PROMOTION_PRODUCT_PRODUCT';cost='stat_cost_for_roi2' if scene=='OVERALL_PROJECT' else 'stat_cost'
 q=dict(advertiser_id=account,start_time=day+' 00:00:00',end_time=at.strftime('%Y-%m-%d %H:%M:%S'),data_topic=topic,metrics=[cost,GMV],filters=[])
 check();sales=sorted_product_head(api,q,GMV);check();spend=sorted_product_head(api,q,cost)
 ids=list(dict.fromkeys([sales['id'],spend['id']]));names={}
 metadata=dict(q,dimensions=['qianchuan_product_id','qianchuan_product_name'],filters=[{'field':'qianchuan_product_id','operator':7,'values':ids}],order_by=[],page_size=10)
 for r in pages(api,REPORT,metadata,'rows'):
  check();pid=str(r['dimensions']['qianchuan_product_id']['Value']);name=r['dimensions']['qianchuan_product_name']['ValueStr']
  if pid not in ids or not isinstance(name,str) or not name.strip():raise QueryError('榜首商品名称身份不匹配')
  names[pid]=name
 if set(names)!=set(ids):raise QueryError('榜首商品名称未完整返回')
 return dict(product_scope='lj-推商品 · 商品推广',product_accounts=[account],top_sales_product=dict(id=sales['id'],name=names[sales['id']],gmv=sales['value']),top_spend_product=dict(id=spend['id'],name=names[spend['id']],spend=spend['value']),ranking_method='platform_sorted_head',ranking_coverage=dict(active_scene=scene,zero_scene='UNI_PROJECT' if scene=='OVERALL_PROJECT' else 'OVERALL_PROJECT',sales_catalog_total=sales['catalog_total'],spend_catalog_total=spend['catalog_total']))


def product_rankings(api,at,check,coverage=None,prefer_atomic=True):
 account='1822285412789258';day=at.date().isoformat();products={};seen=set();counts={}
 # A proven-zero second scene cannot change either maximum. Rank the active scene
 # directly at SKU grain, without traversing an ever-changing catalog.
 verified=[c for c in (coverage or []) if c.get('account')==account]
 if prefer_atomic and len(verified)==2 and {c.get('scene') for c in verified}=={'OVERALL_PROJECT','UNI_PROJECT'}:
  try:
   active=[c['scene'] for c in verified if number(c['gmv'])>0 or number(c['spend'])>0]
   zero=[c['scene'] for c in verified if number(c['gmv'])==0 and number(c['spend'])==0]
   if len(active)==1 and len(zero)==1:return single_scene_rankings(api,at,check,active[0])
  except (ValueError,KeyError,TypeError,ArithmeticError):pass
 for scene,topic,cost in [('OVERALL_PROJECT','OVERALL_ROI_PRODUCT_PRODUCT','stat_cost_for_roi2'),('UNI_PROJECT','SITE_PROMOTION_PRODUCT_PRODUCT','stat_cost')]:
  check();verified=[c for c in (coverage or []) if c['account']==account and c['scene']==scene]
  if verified and verified[0].get('gmv')==0 and verified[0].get('spend')==0:counts[scene]=0;continue
  q=dict(advertiser_id=account,start_time=day+' 00:00:00',end_time=at.strftime('%Y-%m-%d %H:%M:%S'),data_topic=topic,dimensions=['qianchuan_product_id','qianchuan_product_name'],metrics=[cost,GMV],filters=[],order_by=[],page_size=200)
  count=0
  for row in pages(api,REPORT,q,'rows'):
   check();dims=row['dimensions'];pid=str(dims['qianchuan_product_id']['Value']);name=dims['qianchuan_product_name']['ValueStr'];key=(scene,pid,name)
   if not pid.isdigit() or not isinstance(name,str) or not name.strip() or key in seen:raise QueryError('商品标识缺失或分页重复')
   seen.add(key);count+=1;p=products.setdefault(pid,dict(id=pid,name=name,gmv=Decimal(0),spend=Decimal(0)))
   p['gmv']+=number(row['metrics'][GMV]['Value']);p['spend']+=number(row['metrics'][cost]['Value'])
  counts[scene]=count
  if not count:raise QueryError('商品明细为空且没有明确零值证明')
 result=dict(product_scope='lj-推商品 · 商品推广',product_accounts=[account],product_rows=counts,top_sales_product=None,top_spend_product=None)
 if products:
  for key,metric in [('top_sales_product','gmv'),('top_spend_product','spend')]:
   winner=sorted(products.values(),key=lambda p:(-p[metric],p['id']))[0]
   result[key]=dict(id=winner['id'],name=winner['name'],**{metric:float(winner[metric])})
 return result

def cached_products(root,at):
 from datetime import datetime,timedelta
 candidates=[]
 files=[root/'last_product_rankings.json',root/'workbench_kpis.json']+list((root/'kpi_evidence').glob('*/snapshot.json'))
 for file in files:
  try:
   d=json.loads(file.read_text());stamp=datetime.fromisoformat(d.get('product_observed_at') or d['observed_at'])
   if d.get('date')!=at.date().isoformat() or stamp.tzinfo is None or stamp.astimezone(TZ).date()!=at.date() or stamp>at+timedelta(minutes=5) or at-stamp>timedelta(minutes=90):continue
   if d.get('product_accounts')!=['1822285412789258'] or d.get('product_scope')!='lj-推商品 · 商品推广':continue
   for key,metric in [('top_sales_product','gmv'),('top_spend_product','spend')]:
    p=d[key]
    if not isinstance(p['name'],str) or not p['name'].strip() or not str(p['id']).isdigit():raise ValueError()
    number(p[metric])
   result={key:d[key] for key in ('product_accounts','product_scope','top_sales_product','top_spend_product')}
   result.update(date=at.date().isoformat(),product_observed_at=stamp.isoformat(),product_state='cached')
   candidates.append((stamp,result))
  except (OSError,ValueError,KeyError,TypeError,ArithmeticError):continue
 return max(candidates,key=lambda p:p[0])[1] if candidates else None

def refresh(store,api_factory=OfficialAPI):
 root=store.root
 with run_lock(root):
  started=now();out=root/'kpi_evidence'/started.strftime('%Y%m%dT%H%M%S');out.mkdir(parents=True,exist_ok=True)
  state=dict(phase='querying',started_at=started.isoformat(),interval_minutes=15,evidence=str(out.relative_to(root)))
  save(root/'kpi_status.json',state)
  def check():
   if now().date()!=started.date():raise RuntimeError('跨日采集已取消')
   if (now()-started).total_seconds()>1200:raise RuntimeError('当日数据采集超时')
  try:
   api=api_factory(check,out);api.prepare();result=collect_account_totals(api,started,check);check()
   try:
    result.update(product_rankings(api,started,check,result['coverage']))
    result.update(product_observed_at=started.isoformat(),product_state='ready')
    if result['top_sales_product'] is not None and result['top_spend_product'] is not None:save(root/'last_product_rankings.json',result)
    result['notes']=[] if result['gmv'] is not None else result['notes']
    if result['top_sales_product'] is None:result['notes'].append('lj-推商品暂无可排名商品')
   except (QueryError,ValueError,KeyError,TypeError,ArithmeticError):
    previous=cached_products(root,now())
    if previous:
     result.update(previous);result['notes']=['本轮商品更新未完成；显示上次核验结果']
    else:result['notes']=['lj-推商品明细不完整，商品排名待核验']
   save(out/'snapshot.json',result)
   if result['query_failures']<result['requests_expected']:save(root/'workbench_kpis.json',result)
   state.update(phase='failed' if result['query_failures']==result['requests_expected'] else 'ready' if result.get('product_state')!='cached' and all(result[k] is not None for k in ('gmv','spend','top_sales_product','top_spend_product')) else 'partial',finished_at=now().isoformat(),notes=result['notes'])
  except Exception as exc:
   # Keep safe codes/types only; transport exception strings may contain URLs.
   state.update(phase='failed',finished_at=now().isoformat(),error='千川取数未完成：'+type(exc).__name__)
   save(root/'kpi_status.json',state);raise
  if result['query_failures']:state['error']='千川查询失败 '+str(result['query_failures'])+' 个场景'
  save(root/'kpi_status.json',state);return result

def initial_delay(root,at):
 try:
  state=json.loads((root/'kpi_status.json').read_text());cached=json.loads((root/'workbench_kpis.json').read_text())
  if state['phase'] not in ('ready','partial') or cached['date']!=at.date().isoformat():return 0
  from datetime import datetime
  finished=datetime.fromisoformat(state['started_at'])
  if finished.tzinfo is None:return 0
  elapsed=(at-finished).total_seconds()
  return max(0,900-elapsed) if elapsed>=0 else 0
 except (OSError,ValueError,KeyError,TypeError):return 0

def background(store,stop):
 def loop():
  if stop.wait(initial_delay(store.root,now())):return
  while not stop.is_set():
   if not is_open():
    stop.wait(min(60,max(1,(next_open()-now()).total_seconds())));continue
   tick=time.monotonic()
   try:refresh(store)
   except Exception:pass
   stop.wait(max(60,900-(time.monotonic()-tick)))
 thread=threading.Thread(target=loop,name='workbench-kpis',daemon=True);thread.start();return thread

def main():
 p=argparse.ArgumentParser();p.add_argument('--state',type=Path);a=p.parse_args()
 result=refresh(Store(a.state) if a.state else Store());print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
