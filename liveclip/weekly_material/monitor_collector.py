from .schedule import is_open, next_open
"""Read-only detail collection; independent cache and lock, shared API queue."""
from pathlib import Path
from datetime import datetime,timedelta
import argparse,fcntl,json,threading,time
from .core import Store,ROOT,ACCOUNTS,now,TZ
from .api import OfficialAPI,REPORT,PLAN_LIST,VIDEO
from .kpi_collector import save,product_rankings
from .monitor import amount,merge_rows,paged
from .workbench import load,kpis
GMV='total_pay_order_gmv_include_coupon_for_roi2'

def parse_plan(raw,account,scene):
 info=raw['ad_info'];stats=raw['stats_info']
 return dict(id=str(info['id']),name=info['name'],account_id=account,gmv=float(amount(stats[GMV])) if stats is not None else None,spend=float(amount(stats['stat_cost'])) if stats is not None else None,delivery_status=info.get('status',''),scene=scene)

def zeros(store,at):
 d=load(store.root/'workbench_kpis.json') or {};valid=kpis(store.root/'workbench_kpis.json',at)
 if valid['gmv'] is None or valid['spend'] is None:return set()
 try:
  c=d['coverage'];expected={(a,s) for a in ACCOUNTS for s in ('OVERALL_PROJECT','UNI_PROJECT')}
  if {(r['account'],r['scene']) for r in c}!=expected or len(c)!=4:return set()
  if sum(amount(r['gmv']) for r in c)!=amount(d['gmv']) or sum(amount(r['spend']) for r in c)!=amount(d['spend']):return set()
  return {(r['account'],r['scene']) for r in c if amount(r['gmv'])==0 and amount(r['spend'])==0}
 except (KeyError,ValueError,TypeError,ArithmeticError):return set()

def write_section(root,kind,rows,at,complete,coverage,note):
 rows=merge_rows(rows,combine=kind=='products',allow_unknown=True)
 missing=sum(r['gmv'] is None or r['spend'] is None for r in rows);special=sum(c.get('unresolved',0) for c in coverage)
 complete=complete and not missing and not special and all(c.get('complete') for c in coverage)
 if missing:note+=' '+str(missing)+'条记录金额未知，不能视为零。'
 if special:
  special_spend=sum(float(c.get('unresolved_spend',0)) for c in coverage);special_gmv=sum(float(c.get('unresolved_gmv',0)) for c in coverage)
  note+=' '+str(special)+'条特殊素材ID记录单列：消耗'+format(special_spend,'.2f')+'元、成交'+format(special_gmv,'.2f')+'元，未纳入单素材排名。'
 value=dict(date=at.date().isoformat(),observed_at=at.isoformat(),status='ready' if complete else 'partial',complete=complete,scope=['1822285412789258'] if kind=='products' else list(ACCOUNTS),rows=rows,coverage=coverage,note=note)
 save(root/(kind+'.json'),value);return value

def import_products(store,at,extra_folders=()):
 """Reuse a complete, current-day official product dataset from the home collector."""
 zero=zeros(store,at);day=at.date().isoformat()
 folders=list((store.root/'kpi_evidence').glob('*'))+list((store.root/'monitor/evidence').glob('*'))+list(extra_folders)
 for folder in sorted(set(folders),key=lambda p:p.stat().st_mtime,reverse=True):
  if not folder.is_dir():continue
  frames={};valid=True;rows=[];coverage=[];timestamps=[]
  for file in folder.glob('api_*.json'):
   d=load(file) or {};q=d.get('query',{});v=d.get('response',{});topic=q.get('data_topic')
   if q.get('advertiser_id')!='1822285412789258' or topic not in ('OVERALL_ROI_PRODUCT_PRODUCT','SITE_PROMOTION_PRODUCT_PRODUCT'):continue
   if q.get('start_time')!=day+' 00:00:00' or not isinstance(q.get('end_time'),str) or q['end_time'][:10]!=day or q.get('dimensions')!=['qianchuan_product_id','qianchuan_product_name']:continue
   if q.get('filters',[]) or q.get('order_by',[]):continue
   if v.get('code')==0:frames.setdefault(topic,{})[q['page']]=v;timestamps.append(file.stat().st_mtime)
  try:
   for scene,topic,cost in [('OVERALL_PROJECT','OVERALL_ROI_PRODUCT_PRODUCT','stat_cost_for_roi2'),('UNI_PROJECT','SITE_PROMOTION_PRODUCT_PRODUCT','stat_cost')]:
    if ('1822285412789258',scene) in zero:coverage.append(dict(account='1822285412789258',scene=scene,rows=0,complete=True,proof='账户汇总明确为零'));continue
    source=frames.get(topic,{})
    if not source:valid=False;break
    count=0;identities=set()
    for raw in paged(lambda p:source[p],'rows'):
     dim=raw['dimensions'];pid=str(dim['qianchuan_product_id']['Value']);name=dim['qianchuan_product_name']['ValueStr'];key=(pid,name)
     if key in identities:raise ValueError('重复商品行')
     identities.add(key);count+=1;rows.append(dict(id=pid,name=name,account_id='1822285412789258',gmv=raw['metrics'][GMV]['Value'],spend=raw['metrics'][cost]['Value'],scene=scene))
    if not count:raise ValueError('商品空明细缺少明确零值证明')
    coverage.append(dict(account='1822285412789258',scene=scene,rows=count,complete=True))
   if not valid or not timestamps:continue
   observed=datetime.fromtimestamp(min(timestamps),TZ)
   if at-observed>timedelta(minutes=90):continue
   write_section(store.root/'monitor','products',rows,observed,True,coverage,'lj-推商品 · 商品推广；完整分页，按商品ID合并两类计划。');return True
  except (KeyError,TypeError,ValueError,ArithmeticError):continue
 return False

def material_names(store):
 result={}
 previous=load(store.root/'monitor/materials.json') or {}
 for r in previous.get('rows',[]):
  if isinstance(r.get('name'),str) and not r['name'].startswith('素材 '):result[(r['account_id'],r['id'])]=r['name']
 for r in store.candidates():result[(r['account_id'],str(r['material_id']))]=r['name']
 folder=ROOT/'outputs/weekly_material_20261123_20261129'
 for account in ACCOUNTS:
  for file in folder.glob(account+'_videos_*.json'):
   d=load(file) or {};data=d.get('response',d).get('data',{})
   for r in data.get('list',[]):
    if r.get('material_id') and r.get('filename'):result[(account,str(r['material_id']))]=r['filename']
 return result

def enrich_material_names(api,rows,check):
 # Fetch metadata for at most the union of the top 50 by each amount per account.
 for account in ACCOUNTS:
  subset=[r for r in rows if r['account_id']==account];candidates={}
  for metric in ('gmv','spend'):
   for r in sorted(subset,key=lambda r:-(r.get(metric) or 0))[:50]:
    if r['name']=='素材 '+r['id']:candidates[r['id']]=r
  if not candidates:continue
  check();q=dict(advertiser_id=account,filtering={'material_ids':[int(i) for i in candidates]},page_size=100);names={}
  for item in paged(lambda p:api.get(VIDEO,dict(q,page=p)),'list'):
   mid=str(item['material_id']);name=item.get('filename')
   if mid not in candidates or mid in names:raise ValueError('素材名称身份不匹配')
   if isinstance(name,str) and name.strip():names[mid]=name
  for mid,name in names.items():candidates[mid]['name']=name

def refresh(store,only=None):
 root=store.root/'monitor';root.mkdir(parents=True,exist_ok=True)
 with (root/'run.lock').open('a') as lock:
  try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:return
  started=now();out=root/'evidence'/started.strftime('%Y%m%dT%H%M%S');out.mkdir(parents=True)
  state=dict(phase='querying',started_at=started.isoformat(),interval_minutes=60,sections={});save(root/'status.json',state)
  def check():
   if now().date()!=started.date() or (now()-started).total_seconds()>1500:raise RuntimeError('明细采集超时或跨日')
  try:
   import_products(store,started)
   api=OfficialAPI(check,out);api.prepare();zero=zeros(store,started);day=started.date().isoformat();common=dict(start_time=day+' 00:00:00',end_time=started.strftime('%Y-%m-%d %H:%M:%S'),page_size=100)
   if only is None:
    state['current_section']='products';save(root/'status.json',state)
    try:
     proof=[dict(account=a,scene=s,gmv=0,spend=0) for a,s in zero]
     product_rankings(api,started,check,proof,prefer_atomic=False)
     if not import_products(store,now(),[out]):raise ValueError('完整商品明细尚未核验')
     state['sections']['products']='ready'
    except Exception as exc:
     state['sections']['products']='failed';state.setdefault('errors',{})['products']=type(exc).__name__
   for kind in ((only,) if only else ('plans','materials')):
    rows=[];coverage=[];state['current_section']=kind;save(root/'status.json',state)
    try:
     if kind=='plans':
      scopes=[(a,scene,goal) for a in ACCOUNTS for scene in ('OVERALL_PROJECT','UNI_PROJECT') for goal in ('LIVE_PROM_GOODS','VIDEO_PROM_GOODS')]
      for account,scene,goal in scopes:
       check()
       if (account,scene) in zero:coverage.append(dict(account=account,scene=scene,goal=goal,rows=0,complete=True,proof='账户汇总明确为零'));continue
       q=dict(common,advertiser_id=account,adlab_scene=scene,marketing_goal=goal,filtering={'status':'ALL'},fields=['stat_cost',GMV])
       current=dict(account=account,scene=scene,goal=goal,rows=0,complete=False);coverage.append(current)
       def progress(count,total,done):
        current.update(rows=count,total=total,complete=done);write_section(root,kind,rows,started,False,coverage,'两账号 · 展示有消耗或成交的计划；完整采集前为暂列榜。')
       for raw in paged(lambda p:api.get(PLAN_LIST,dict(q,page=p)),'ad_list','total_num',progress):
        r=parse_plan(raw,account,scene);r['goal']=goal
        if r['gmv'] is None or r['spend'] is None or r['gmv'] or r['spend']:rows.append(r)
       if goal=='VIDEO_PROM_GOODS' and any(r['account_id']==account and r['scene']==scene and r.get('goal')==goal and r['gmv'] is None for r in rows):
        topic='OVERALL_ROI_PRODUCT_PROJECT' if scene=='OVERALL_PROJECT' else 'SITE_PROMOTION_PRODUCT_AD';cost='stat_cost_for_roi2' if scene=='OVERALL_PROJECT' else 'stat_cost'
        metricq=dict(common,advertiser_id=account,data_topic=topic,dimensions=['ad_id'],metrics=[cost,GMV],filters=[],order_by=[])
        mapping={}
        for raw in paged(lambda p:api.get(REPORT,dict(metricq,page=p)),'rows'):
         pid=str(raw['dimensions']['ad_id']['Value'])
         if pid in mapping:raise ValueError('计划报表重复')
         mapping[pid]=dict(gmv=float(amount(raw['metrics'][GMV]['Value'])),spend=float(amount(raw['metrics'][cost]['Value'])))
        for r in rows:
         if r['account_id']==account and r['scene']==scene and r.get('goal')==goal and r['id'] in mapping:r.update(mapping[r['id']])
     else:
      from .registry import read_registry,match_registry
      from .api import collect_metrics,attach_metrics
      registry=read_registry(store.root)
      issues=list(registry['issues'])
      for account in ACCOUNTS:
       current=dict(account=account,rows=0,complete=False);coverage.append(current)
       try:
        check();entries=[e for e in registry['entries'] if e['account_id']==account and e['upload_date']<=day]
        matched,problems=match_registry(api,entries);issues+=problems
        metrics=collect_metrics(api,account,[r['material_id'] for r in matched],day,day)
        for r in attach_metrics(matched,metrics):
         rows.append(dict(id=r['material_id'],name=r['name'],account_id=account,gmv=r['gmv'],spend=r['cost']))
        current.update(rows=len(matched),complete=not any(i['status']!='重复登记' for i in problems) and not registry['issues'])
       except Exception as exc:
        current['error']=type(exc).__name__;issues.append(dict(account_id=account,status='账号查询失败',reason=type(exc).__name__))
        state.setdefault('errors',{})[kind]='部分登记账号查询未完成'
     check();rows=[r for r in rows if r['gmv'] is None or r['spend'] is None or r['gmv'] or r['spend']];section=write_section(root,kind,rows,started,True,coverage,'两账号 · 有消耗或成交的'+('计划；平台状态以采集时为准。' if kind=='plans' else '视频素材；未匹配名称的条目展示素材ID。'));
     if kind=='materials':
      section.update(source_mode=registry['source_mode'],source_signature=registry['source_signature'],registry_issues=issues,note='仅飞书登记素材 · 按登记账号、素材名和上传日期匹配；未匹配及重名单列，不补零。')
      save(root/(kind+'.json'),section)
     state['sections'][kind]=section['status']
    except Exception as exc:
     state['sections'][kind]='failed';state.setdefault('errors',{})[kind]=type(exc).__name__
    save(root/'status.json',state)
   state.update(phase='complete' if all(v=='ready' for v in state['sections'].values()) else 'partial',finished_at=now().isoformat())
  except Exception as exc:state.update(phase='failed',finished_at=now().isoformat(),error=type(exc).__name__)
  save(root/'status.json',state)
  return state

def background(store,stop):
 def loop():
  state=load(store.root/'monitor/status.json') or {}
  try:
   stamp=datetime.fromisoformat(state['started_at']);delay=max(0,3600-(now()-stamp).total_seconds()) if state.get('phase') in ('complete','partial') else 0
  except (KeyError,TypeError,ValueError):delay=0
  if stop.wait(delay):return
  while not stop.is_set():
   if not is_open():
    stop.wait(min(60,max(1,(next_open()-now()).total_seconds())));continue
   tick=time.monotonic()
   try:refresh(store)
   except Exception:pass
   stop.wait(max(60,3600-(time.monotonic()-tick)))
 t=threading.Thread(target=loop,name='qianchuan-details',daemon=True);t.start();return t

def main():
 p=argparse.ArgumentParser();p.add_argument('--state',type=Path);p.add_argument('--kind',choices=('plans','materials'));a=p.parse_args();print(json.dumps(refresh(Store(a.state) if a.state else Store(),a.kind),ensure_ascii=False))
if __name__=='__main__':main()
