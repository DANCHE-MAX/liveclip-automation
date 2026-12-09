"""Read-only account ranking adapter with explicit data age."""
import json,math
from pathlib import Path
import os
from datetime import datetime
PATH=Path(os.environ.get('LIVECLIP_PRODUCT_CONTROL_DIR', str(Path.home()/'Documents/ChatGPT/bot/data/product_control')))/'account_rankings.json'
ACCOUNTS={'1822285412789258':'LJ推商品','1809771121270858':'KOC1'}
def read(at,path=PATH):
 try:d=json.loads(Path(path).read_text())
 except (OSError,ValueError):d={}
 out={'accounts':{}}
 for aid,name in ACCOUNTS.items():
  a=(d.get('accounts') or {}).get(aid,{})
  if not isinstance(a,dict):a={}
  result=dict(a,name=name,account=aid,products=[])
  try:
   t=datetime.fromisoformat(a['observed_at']);fresh=d['date']==at.date().isoformat() and t.tzinfo is not None and t.astimezone(at.tzinfo).date()==at.date() and 0<=(at-t).total_seconds()<=1800
  except (KeyError,TypeError,ValueError):fresh=False
  if a.get('status')=='ready' and fresh:
   try:
    rows=a['products'];assert isinstance(rows,list) and len(rows)<=3
    seen=set()
    for p in rows:
     assert isinstance(p['id'],str) and p['id'].isdigit() and p['id'] not in seen and isinstance(p['name'],str) and p['name'].strip();seen.add(p['id'])
     for k in ('paid_orders','gmv'):
      v=p[k];assert isinstance(v,(float,int)) and not isinstance(v,bool) and math.isfinite(v) and v>=0
     for k in ('spend','roi'):
      v=p.get(k);assert v is None or (isinstance(v,(float,int)) and not isinstance(v,bool) and math.isfinite(v) and v>=0)
    assert all(x['paid_orders']>=y['paid_orders'] for x,y in zip(rows,rows[1:]))
    result['products']=rows;result['status']='ready'
   except (KeyError,ValueError,TypeError,AssertionError):result.update(status='blocked',error='商品排行校验未通过')
  else:result['status']='stale' if a.get('status')=='ready' else a.get('status','pending')
  out['accounts'][aid]=result
 return out
