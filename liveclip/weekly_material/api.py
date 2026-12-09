"""GET-only account/material reader using the installed shared API lane."""
from datetime import date,datetime
from decimal import Decimal
import json,urllib.request,urllib.parse,urllib.error
from .core import ACCOUNTS
from .schedule import require_open,guard

VIDEO='/open_api/v1.0/qianchuan/video/get/'
PLAN_LIST='/open_api/v1.0/qianchuan/uni_promotion/list/'
REPORT='/open_api/v1.0/qianchuan/report/uni_promotion/data/get/'
ACCOUNT_REPORT='/open_api/v1.0/qianchuan/report/all_promotion/get/'
KEYS=('impressions','clicks','ctr','cvr','cost','roi','gmv')
class QueryError(RuntimeError):pass

def clean(value):
 if isinstance(value,dict):return {k:clean(v) for k,v in value.items() if not any(t in k.lower() for t in ('token','secret','url','avatar'))}
 if isinstance(value,list):return [clean(v) for v in value]
 return value

class OfficialAPI:
 def __init__(self,check,out):
  require_open()
  from liveclip.qianchuan_auth import load_service
  from liveclip.api_pacing import RequestPacer
  self.service=load_service();self.pacer=RequestPacer(priority=10);self.check=guard(check);self.out=out;self.counter=0;self.probed=set();self.token=None
 def prepare(self):
  self.check()
  with urllib.request.urlopen('http://127.0.0.1:8081/health',timeout=10) as r:h=json.load(r)
  if not h.get('ok') or str(h.get('app_id'))!=str(self.service.APP_ID) or not h.get('access_token_present'):raise QueryError('千川本地服务未就绪')
  for a in ACCOUNTS:
   self.check();self.service.ACCOUNT_ID=a
   p=self.service._probe_account(_gate_priority=10)
   (self.out/(a+'_probe.json')).write_text(json.dumps(clean(p),ensure_ascii=False,indent=2))
   if p.get('code')!=0:raise QueryError('账号权限探针失败：'+a+' code='+str(p.get('code')))
   self.probed.add(a)
  self.token=self.service._keychain_read(self.service.ACCESS_SERVICE)
  if not self.token:raise QueryError('千川凭据不可用')
 def get(self,path,params):
  if path not in (VIDEO,REPORT,ACCOUNT_REPORT,PLAN_LIST) or str(params.get('advertiser_id')) not in self.probed:raise QueryError('只读范围不匹配')
  self.check();q=urllib.parse.urlencode({k:json.dumps(v,separators=(',',':')) if isinstance(v,(dict,list)) else str(v) for k,v in params.items()})
  req=urllib.request.Request('https://api.oceanengine.com'+path+'?'+q,headers={'Access-Token':self.token},method='GET')
  def remaining():self.check();return 600
  for attempt in range(2):
   self.check()
   with self.pacer.request(remaining=remaining) as slot:
    self.check();slot.describe('GET',path,'weekly_material')
    try:
     with urllib.request.urlopen(req,timeout=25) as r:v=json.load(r)
    except urllib.error.HTTPError as e:
     if e.code==429:slot.result({'code':429})
     raise QueryError('千川HTTP错误：'+str(e.code)) from None
    slot.result(v)
   self.counter+=1
   (self.out/f'api_{self.counter:04d}.json').write_text(json.dumps({'query':params,'response':clean(v)},ensure_ascii=False,indent=2))
   self.check()
   if v.get('code') not in (40100,429) or attempt==1:return v
  raise QueryError('千川查询失败')

def pages(api,path,q,key):
 seen_total=None;count=0
 for page in range(1,101):
  v=api.get(path,dict(q,page=page))
  if v.get('code')!=0:raise QueryError('千川查询失败 code='+str(v.get('code'))+' '+str(v.get('message','')))
  try:
   data=v['data'];info=data['page_info'];total=(info['total_number'],info['total_page']);batch=data[key]
   if any(type(n)!=int or n<0 for n in total) or info['page']!=page or not isinstance(batch,list):raise ValueError()
   if total[1]>100 or (total[0] and not total[1]):raise ValueError()
   if seen_total is not None and total!=seen_total:raise ValueError()
   seen_total=total;count+=len(batch)
   if total[0]>0 and not batch:raise ValueError()
   yield from batch
   if page>=max(1,total[1]):
    if count!=total[0]:raise ValueError()
    return
  except (KeyError,TypeError,ValueError):raise QueryError('分页不完整或分页总数发生变化') from None
 raise QueryError('分页超出上限')

def collect_uploads(api,account,start,end):
 rows=[];seen=set()
 q={'advertiser_id':account,'filtering':{'start_time':start,'end_time':end},'page_size':100}
 for v in pages(api,VIDEO,q,'list'):
  try:
   mid=str(v['material_id']);created=v['create_time'];datetime.fromisoformat(created)
   if not mid.isdigit() or not start<=created[:10]<=end or mid in seen or not isinstance(v['filename'],str):raise ValueError()
   seen.add(mid);rows.append({'account_id':account,'account':ACCOUNTS[account],'material_id':mid,'name':v['filename'],'created':created})
  except (KeyError,ValueError,TypeError):raise QueryError('上传记录ID、时间或唯一性校验失败') from None
 return rows

def metric_fields(account):
 fields=['live_show_count_for_roi2_v2','live_watch_count_for_roi2_v2','live_cvr_rate_for_roi2_v2','live_convert_rate_for_roi2_v2'] if account=='1799551556946955' else ['product_show_count_for_roi2','product_click_count_for_roi2','product_cvr_rate_for_roi2','product_convert_rate_for_roi2']
 return fields+['stat_cost_for_roi2','total_prepay_and_pay_order_roi2','total_pay_order_gmv_include_coupon_for_roi2']

def collect_metrics(api,account,ids,start,end):
 result={};ids=list(dict.fromkeys(map(str,ids)));fields=metric_fields(account)
 for offset in range(0,len(ids),100):
  batch=ids[offset:offset+100]
  q={'advertiser_id':account,'data_topic':'OVERALL_ROI_LIVE_MATERIAL_VIDEO' if account=='1799551556946955' else 'OVERALL_ROI_PRODUCT_MATERIAL',
     'dimensions':['material_id'],'metrics':fields,'filters':[{'field':'material_id','operator':7,'values':batch},{'field':'roi2_material_type_v3','operator':7,'values':['3']}],
     'start_time':start+' 00:00:00','end_time':end+' 23:59:59','page_size':100,'order_by':[]}
  for row in pages(api,REPORT,q,'rows'):
   try:
    mid=str(row['dimensions']['material_id']['Value'])
    if mid not in batch or mid in result:raise ValueError()
    numbers={}
    for key,field in zip(KEYS,fields):
     raw=row['metrics'][field]['Value']
     if raw is None or isinstance(raw,bool):raise ValueError()
     val=Decimal(str(raw))
     if not val.is_finite() or val<0:raise ValueError()
     if key in ('impressions','clicks') and val!=val.to_integral_value():raise ValueError()
     numbers[key]=int(val) if key in ('impressions','clicks') else float(val)
    result[mid]=numbers
   except (KeyError,ValueError,TypeError,ArithmeticError):raise QueryError('素材指标缺失、重复或身份不匹配') from None
 return result

def attach_metrics(uploads,metrics):
 return [dict(row,**metrics.get(row['material_id'],dict.fromkeys(KEYS)),status='已查询' if row['material_id'] in metrics else '未返回报表行') for row in uploads]
