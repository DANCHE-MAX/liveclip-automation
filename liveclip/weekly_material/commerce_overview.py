"""Three-account product promotion overview from the shared read-only collector."""
import json,math
from pathlib import Path
import os
from datetime import datetime
PATH=Path(os.environ.get('LIVECLIP_PRODUCT_CONTROL_DIR', str(Path.home()/'Documents/ChatGPT/bot/data/product_control')))/'account_totals.json'
ACCOUNTS={'1809771121270858':'KOC1（0858）','1822285412789258':'LJ推商品（9258）','1862361417802759':'试验账号（2759）'}
SCOPE='KOC1 0858 + LJ推商品 9258 + 试验账号 2759 · 商品推广'
def read(at,path=PATH):
 try:d=json.loads(Path(path).read_text())
 except (OSError,ValueError):d={}
 result=dict(date=at.date().isoformat(),accounts=list(ACCOUNTS),gmv=None,spend=None,top_sales_product=None,top_spend_product=None,observed_at=None,product_observed_at=None,product_state='pending',status='pending',source='千川商品推广账户汇总 · 全域及乘方',note='',coverage=[],collection={'phase':d.get('phase','pending'),'started_at':d.get('started_at')})
 stamps=[];valid=[];notes=[]
 for aid,name in ACCOUNTS.items():
  a=(d.get('accounts') or {}).get(aid,{})
  status=a.get('status','pending');value=dict(account=aid,name=name,status=status,gmv=None,spend=None,observed_at=a.get('observed_at'),error=a.get('error'))
  try:
   stamp=datetime.fromisoformat(a['observed_at'])
   if d.get('date')!=at.date().isoformat() or stamp.tzinfo is None or stamp.astimezone(at.tzinfo).date()!=at.date() or not 0<=(at-stamp).total_seconds()<=1800:status='stale';raise ValueError()
   if status!='ready':raise ValueError()
   coverage=a['coverage']
   if len(coverage)!=2 or {c['scene'] for c in coverage}!={'OVERALL_PROJECT','UNI_PROJECT'}:raise ValueError()
   for key in ('gmv','spend'):
    v=a[key]
    if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v<0:raise ValueError()
   value.update(gmv=a['gmv'],spend=a['spend']);valid.append(value);stamps.append(stamp)
  except (KeyError,TypeError,ValueError):
   if status=='ready':status='blocked'
  value['status']=status;result['coverage'].append(value)
  notes.append(name+'：'+({'ready':'已更新','querying':'采集中','stale':'已过期','blocked':'读取失败','pending':'等待采集'}.get(status,status)))
 if len(valid)==len(ACCOUNTS):
  result.update(gmv=sum(v['gmv'] for v in valid),spend=sum(v['spend'] for v in valid),observed_at=min(stamps).isoformat(),status='ready')
 else:result['status']='partial' if valid else 'pending'
 result['note']='；'.join(notes)+'。千川归因口径，非去重店铺GMV。'
 return result

def apply_leaders(metric,at,path=PATH.with_name('product_leaders.json')):
 metric.update(top_sales_product=None,top_spend_product=None,product_state='pending',product_note='等待三账号完整商品排名')
 try:d=json.loads(Path(path).read_text())
 except (OSError,ValueError):return
 metric['product_state']=d.get('status','pending')
 metric['product_note']={'querying':'三账号完整商品排名采集中','blocked':'商品排名读取失败：'+str(d.get('error','待核验'))}.get(d.get('status'),'商品排名覆盖待核验')
 try:
  if d['status']!='ready' or d['date']!=at.date().isoformat() or set(d['accounts'])!=set(ACCOUNTS) or set(d['coverage'])!=set(ACCOUNTS):return
  stamps=[]
  for a in d['coverage'].values():
   stamp=datetime.fromisoformat(a['observed_at'])
   if stamp.tzinfo is None or stamp.astimezone(at.tzinfo).date()!=at.date() or not 0<=(at-stamp).total_seconds()<=1800:raise ValueError('stale')
   if len(a['scenes'])!=2 or {c['scene'] for c in a['scenes']}!={'OVERALL_PROJECT','UNI_PROJECT'} or not all(c.get('complete') is True for c in a['scenes']):raise ValueError('coverage')
   stamps.append(stamp)
  for key,field in [('top_sales_product','gmv'),('top_spend_product','spend')]:
   p=d.get(key)
   if p is None:continue
   v=p[field]
   if not isinstance(p['id'],str) or not p['id'].isdigit() or not isinstance(p['name'],str) or not p['name'].strip() or isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or v<0:raise ValueError('value')
  metric.update(top_sales_product=d.get('top_sales_product'),top_spend_product=d.get('top_spend_product'),product_state='ready',product_observed_at=min(stamps).isoformat(),product_observed_until=max(stamps).isoformat(),product_scope='三账号全部商品，同商品ID合并',product_note='全部商品已核验' if d.get('top_sales_product') else '当日暂无可排名商品')
 except (KeyError,ValueError,TypeError):metric.update(product_state='stale',product_note='商品排名不完整或已过期，等待更新')
