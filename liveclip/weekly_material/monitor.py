"""Validated, read-only data view for the Qianchuan detail page."""
from datetime import datetime,timedelta
from decimal import Decimal
from pathlib import Path
import json,math
from .core import ACCOUNTS,TZ,now
from .workbench import build as home,load

KINDS=('plans','products','materials')

def amount(value):
 if value is None or isinstance(value,bool):raise ValueError('金额缺失')
 n=Decimal(str(value))
 if not n.is_finite() or n<0 or not math.isfinite(float(n)):raise ValueError('金额无效')
 return n

def merge_rows(rows,combine=False,allow_unknown=False):
 result={}
 for r in rows:
  account=r['account_id'];pid=r['id'];name=r.get('name')
  if account not in ACCOUNTS or not isinstance(pid,str) or not pid.isdigit() or not isinstance(name,str) or not name.strip():raise ValueError('身份缺失')
  key=(account,pid);gmv=None if allow_unknown and r['gmv'] is None else amount(r['gmv']);spend=None if allow_unknown and r['spend'] is None else amount(r['spend'])
  if key in result:
   if not combine:raise ValueError('重复记录')
   result[key]['gmv']=result[key]['gmv']+gmv if result[key]['gmv'] is not None and gmv is not None else None
   result[key]['spend']=result[key]['spend']+spend if result[key]['spend'] is not None and spend is not None else None
  else:result[key]=dict(id=pid,name=name[:500],account_id=account,account=ACCOUNTS[account],gmv=gmv,spend=spend,delivery_status=str(r.get('delivery_status','')),scene=str(r.get('scene','')))
 for r in result.values():
  r['ratio']=float(r['gmv']/r['spend']) if r['spend'] and r['gmv'] is not None else None
  r['gmv']=float(r['gmv']) if r['gmv'] is not None else None;r['spend']=float(r['spend']) if r['spend'] is not None else None
 return list(result.values())

def paged(query,key,total_key='total_number',progress=None):
 expected=None;count=0
 for page in range(1,101):
  v=query(page)
  if v.get('code')!=0:raise ValueError('千川接口 code='+str(v.get('code')))
  data=v['data'];info=data['page_info'];pair=(info[total_key],info['total_page']);batch=data[key]
  if any(type(x)!=int or x<0 for x in pair) or info['page']!=page or not isinstance(batch,list) or (pair[0] and not batch) or pair[1]>100:raise ValueError('分页无效')
  if expected is not None and pair!=expected:raise ValueError('分页总量变化')
  expected=pair;count+=len(batch)
  if count>pair[0]:raise ValueError('分页条数超出总量')
  yield from batch
  done=page>=max(1,pair[1])
  if done and count!=pair[0]:raise ValueError('分页不完整')
  if progress:progress(count,pair[0],done)
  if done:return
 raise ValueError('分页超出上限')

def read_section(path,kind,at):
 result=dict(kind=kind,status='pending',rows=[],observed_at=None,scope=[],complete=False,note='等待首次明细采集',coverage=[])
 d=load(path)
 if not isinstance(d,dict):return result
 if kind=='materials':
  from .registry import SOURCE,signature
  try:
   if d.get('source_mode')!=SOURCE or d.get('source_signature')!=signature(path.parent.parent):raise ValueError()
  except (ValueError,OSError):return dict(result,note='等待读取飞书登记表；旧的全量素材榜已隐藏')
 try:
  observed=datetime.fromisoformat(d['observed_at'])
  if observed.tzinfo is None or observed>at+timedelta(minutes=5):raise ValueError()
  if d['date']!=at.date().isoformat() or observed.astimezone(TZ).date()!=at.date() or at-observed>timedelta(minutes=90):return dict(result,status='stale',observed_at=d['observed_at'],note='明细已过期，等待本轮有效数据')
  scope=d['scope']
  if not isinstance(scope,list) or not scope or any(a not in ACCOUNTS for a in scope) or len(set(scope))!=len(scope):raise ValueError()
  if kind=='products' and scope!=['1822285412789258']:raise ValueError()
  rows=merge_rows(d['rows'],allow_unknown=True)
  if any(r['account_id'] not in scope for r in rows):raise ValueError()
  complete=d.get('complete') is True and all(r['gmv'] is not None and r['spend'] is not None for r in rows)
  return dict(result,status='ready' if complete else 'partial',rows=rows,observed_at=observed.isoformat(),scope=scope,complete=complete,note=str(d.get('note',''))[:600],coverage=d.get('coverage',[]),registry_issues=d.get('registry_issues',[]))
 except (KeyError,TypeError,ValueError,ArithmeticError):return dict(result,status='invalid',note='明细身份、日期或金额未通过校验')

def build(store,at=None):
 at=(at or now()).astimezone(TZ);base=home(store,at=at);root=store.root/'monitor'
 sections={k:read_section(root/(k+'.json'),k,at) for k in KINDS}
 state=load(root/'status.json') or {}
 return dict(date=at.date().isoformat(),generated_at=at.isoformat(),kpis=base['kpis'],collection=state,sections=sections,accounts=[dict(id=a,name=n) for a,n in ACCOUNTS.items()],note='素材仅包含飞书登记名单；计划保持原范围，商品范围为 lj-推商品。成交金额为千川含券归因金额。')
