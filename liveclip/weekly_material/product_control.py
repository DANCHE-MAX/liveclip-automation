"""Read local controller snapshots; never contact advertising APIs."""
import json
from pathlib import Path
import os
from datetime import datetime
PATH=Path(os.environ.get('LIVECLIP_PRODUCT_CONTROL_DIR', str(Path.home()/'Documents/ChatGPT/bot/data/product_control')))/'latest.json'
IDS={'1877736092565596','1876814874386714','1877735728954452'}
def read(at,path=PATH):
 try:
  d=json.loads(Path(path).read_text())
  assert d['schema_version']==1 and d['account']=='1862361417802759'
  assert len(d['rows'])==3 and {r['plan_id'] for r in d['rows']}==IDS
  for r in d['rows']:
   try:
    t=datetime.fromisoformat(r['observed_at'])
    fresh=t.tzinfo is not None and t.astimezone(at.tzinfo).date()==at.date() and 0<=(at-t).total_seconds()<=1800
   except (ValueError,TypeError,KeyError):fresh=False
   if not fresh:
    for key in ('spend','gmv','budget','paid_orders','roi','opt_status','platform_status'):r[key]=None
    r['data_status']='stale'
  attach_plans(d,at,Path(path).with_name('plans.json'))
  return d
 except (OSError,ValueError,KeyError,TypeError,AssertionError):return {'rows':[],'actions':[],'note':'三商品数据待更新'}

PRODUCTS={'1877736092565596':'3843946262768517447','1876814874386714':'3843357096393441306','1877735728954452':'3845423937802600642'}
def attach_plans(d,at,path):
 try:
  inv=json.loads(path.read_text())
  assert inv['account']=='1862361417802759' and isinstance(inv['products'],dict)
 except (OSError,ValueError,KeyError,AssertionError,TypeError):inv={}
 history={}
 if not inv.get('complete'):
  try:
   history=json.loads(path.with_name('plans.last_complete.json').read_text())
   if history.get('account')!='1862361417802759':history={}
  except (OSError,ValueError):pass
 for row in d['rows']:
  pid=PRODUCTS[row['plan_id']];row['product_id']=pid
  row['plans']=inv.get('products',{}).get(pid,[])
  if history:
   present={p['plan_id'] for p in row['plans']}
   for previous in history.get('products',{}).get(pid,[]):
    if previous['plan_id'] not in present:
     previous=dict(previous,historical=True,data_status='stale')
     for k in ('spend','gmv','paid_orders','roi','budget','roi_goal','opt_status','platform_status'):previous[k]=None
     row['plans'].append(previous)
  row['inventory_complete']=inv.get('complete') is True
  row['inventory_at']=inv.get('observed_at')
  row['inventory_scope']=inv.get('scope','全域、乘方与标准商品计划；不含直播')
  row['inventory_error']=inv.get('error') or '；'.join(v.get('error','') for v in inv.get('scenes',{}).values() if not v.get('complete'))
  for plan in row['plans']:
   try:
    t=datetime.fromisoformat(plan['observed_at'])
    fresh=t.tzinfo is not None and t.astimezone(at.tzinfo).date()==at.date() and 0<=(at-t).total_seconds()<=1800 and inv.get('date')==at.date().isoformat()
   except (KeyError,ValueError,TypeError):fresh=False
   if not fresh:
    for key in ('spend','paid_orders','gmv','roi','budget','roi_goal','opt_status','platform_status'):plan[key]=None
    plan['data_status']='stale'
  try:
   t=datetime.fromisoformat(row['inventory_at']);fresh=t.tzinfo is not None and 0<=(at-t).total_seconds()<=1800 and t.astimezone(at.tzinfo).date()==at.date()
  except (TypeError,ValueError):fresh=False
  row['inventory_fresh']=fresh
  if not row['inventory_complete'] and not any(p['plan_id']==row['plan_id'] for p in row['plans']):
   known={k:row.get(k) for k in ('plan_id','spend','gmv','paid_orders','roi','budget','opt_status','platform_status','observed_at','data_status')}
   known.update(name='已核验受控计划',scene='UNI_PROJECT',controlled=True,source='existing_controller',shared_product_count=1,roi_goal=None)
   row['plans'].append(known)
