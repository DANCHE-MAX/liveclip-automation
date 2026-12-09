import unittest,tempfile,json
from pathlib import Path
from datetime import datetime,timedelta
from liveclip.weekly_material.core import TZ
from liveclip.weekly_material.monitor import read_section,merge_rows,paged
AT=datetime(2026,12,2,11,25,tzinfo=TZ)
A='1822285412789258'
def row(id='10',gmv=20,spend=2):return dict(id=id,name='商品'+id,account_id=A,gmv=gmv,spend=spend)
class MonitorTests(unittest.TestCase):
 def test_cross_scene_product_sum_not_cross_account(self):
  rows=merge_rows([row(),row(gmv=3,spend=1),dict(row(),account_id='1799551556946955')],combine=True)
  self.assertEqual(len(rows),2);self.assertEqual(rows[0]['gmv'],23);self.assertEqual(rows[0]['spend'],3)
 def test_invalid_numbers_and_duplicate_plans_rejected(self):
  for val in (None,True,float('nan'),-1):
   with self.assertRaises(ValueError):merge_rows([row(spend=val)])
  with self.assertRaises(ValueError):merge_rows([row(),row()])
 def test_bad_scope_or_old_date_never_current_rank(self):
  with tempfile.TemporaryDirectory() as p:
   path=Path(p)/'plans.json';d=dict(date=AT.date().isoformat(),observed_at=AT.isoformat(),status='ready',rows=[row()],scope=[A],complete=True)
   path.write_text(json.dumps(d));self.assertEqual(read_section(path,'plans',AT)['status'],'ready')
   d['rows'][0]['account_id']='other';path.write_text(json.dumps(d));self.assertEqual(read_section(path,'plans',AT)['rows'],[])
   d['rows']=[row()];d['observed_at']=(AT-timedelta(hours=2)).isoformat();path.write_text(json.dumps(d));self.assertEqual(read_section(path,'plans',AT)['status'],'stale')
 def test_pagination_truncation_and_changed_totals_fail(self):
  def query(page):return {'code':0,'data':{'page_info':{'page':page,'total_num':3,'total_page':2},'ad_list':[row(str(page))]}}
  with self.assertRaises(ValueError):list(paged(query,'ad_list','total_num'))
 def test_zero_and_partial_kept_distinct(self):
  with tempfile.TemporaryDirectory() as p:
   path=Path(p)/'plans.json';d=dict(date=AT.date().isoformat(),observed_at=AT.isoformat(),status='partial',rows=[row(gmv=0,spend=0)],scope=[A],complete=False)
   path.write_text(json.dumps(d));s=read_section(path,'plans',AT);self.assertEqual(s['status'],'partial');self.assertEqual(s['rows'][0]['gmv'],0)

class PlanSourceTests(unittest.TestCase):
 def test_plan_stats_are_plan_identity_not_live_room(self):
  from liveclip.weekly_material.monitor_collector import parse_plan
  raw={'ad_info':{'id':123,'name':'直播计划','status':'DELIVERY_OK'},'stats_info':{'stat_cost':2,'total_pay_order_gmv_include_coupon_for_roi2':10}}
  r=parse_plan(raw,'1799551556946955','OVERALL_PROJECT')
  self.assertEqual(r['id'],'123');self.assertEqual(r['gmv'],10)
  raw['stats_info'].pop('stat_cost')
  with self.assertRaises(KeyError):parse_plan(raw,'1799551556946955','OVERALL_PROJECT')

class MissingMetricTests(unittest.TestCase):
 def test_explicit_null_stats_preserves_unknown_plan(self):
  from liveclip.weekly_material.monitor_collector import parse_plan
  r=parse_plan({'ad_info':{'id':123,'name':'直播计划'},'stats_info':None},'1799551556946955','OVERALL_PROJECT')
  self.assertIsNone(r['gmv']);self.assertIsNone(r['spend'])
  normalized=merge_rows([r],allow_unknown=True);self.assertIsNone(normalized[0]['spend'])
 def test_unknown_metrics_cannot_be_claimed_complete_by_cache(self):
  with tempfile.TemporaryDirectory() as p:
   path=Path(p)/'plans.json';path.write_text(json.dumps(dict(date=AT.date().isoformat(),observed_at=AT.isoformat(),status='ready',rows=[row(gmv=None)],scope=[A],complete=True)))
   data=read_section(path,'plans',AT);self.assertEqual(data['status'],'partial');self.assertIsNone(data['rows'][0]['gmv'])

class ProductEvidenceTests(unittest.TestCase):
 def test_empty_scene_without_explicit_zero_does_not_produce_complete_product_table(self):
  from liveclip.weekly_material.core import Store
  from liveclip.weekly_material.monitor_collector import import_products
  with tempfile.TemporaryDirectory() as p:
   store=Store(Path(p));out=store.root/'kpi_evidence/run';out.mkdir(parents=True)
   for index,topic in enumerate(('OVERALL_ROI_PRODUCT_PRODUCT','SITE_PROMOTION_PRODUCT_PRODUCT')):
    cost='stat_cost_for_roi2' if index==0 else 'stat_cost'
    raw={'dimensions':{'qianchuan_product_id':{'Value':'10'},'qianchuan_product_name':{'ValueStr':'商品'}},'metrics':{cost:{'Value':1},'total_pay_order_gmv_include_coupon_for_roi2':{'Value':10}}}
    d={'query':dict(advertiser_id=A,data_topic=topic,start_time='2026-12-02 00:00:00',end_time='2026-12-02 23:59:59',dimensions=['qianchuan_product_id','qianchuan_product_name'],page=1),'response':{'code':0,'data':{'page_info':{'page':1,'total_number':0 if index==0 else 1,'total_page':0 if index==0 else 1},'rows':[] if index==0 else [raw]}}}
    path=out/('api_'+str(index)+'.json');path.write_text(json.dumps(d))
    import os;os.utime(path,(AT.timestamp(),AT.timestamp()))
   self.assertFalse(import_products(store,AT));self.assertFalse((store.root/'monitor/products.json').exists())

class MaterialNameTests(unittest.TestCase):
 def test_names_are_matched_by_account_and_material_id_without_changing_metrics(self):
  from liveclip.weekly_material.monitor_collector import enrich_material_names
  records=[dict(row(),name='素材 10'),dict(row('11'),name='已有名称')]
  class API:
   def get(self,path,q):
    self_query=q
    return {'code':0,'data':{'page_info':{'page':1,'total_number':1,'total_page':1},'list':[{'material_id':10,'filename':'12月2日小王外套-黑色'}]}}
  enrich_material_names(API(),records,lambda:None)
  self.assertEqual(records[0]['name'],'12月2日小王外套-黑色');self.assertEqual(records[0]['gmv'],20);self.assertEqual(records[1]['name'],'已有名称')

class RegistrySourceTests(unittest.TestCase):
 def test_missing_registry_never_scans_account_materials(self):
  from unittest.mock import patch
  from liveclip.weekly_material.core import Store
  from liveclip.weekly_material.monitor_collector import refresh
  calls=[]
  class API:
   def __init__(self,*args):pass
   def prepare(self):pass
   def get(self,*args):calls.append(args);raise AssertionError('must not scan materials')
  with tempfile.TemporaryDirectory() as p,patch('liveclip.weekly_material.monitor_collector.OfficialAPI',API):
   store=Store(Path(p));state=refresh(store,'materials')
   self.assertEqual(calls,[]);self.assertEqual(state['sections']['materials'],'failed')

class FilteredProductEvidenceTests(unittest.TestCase):
 def test_winner_name_lookup_is_not_imported_as_full_product_catalog(self):
  from unittest.mock import patch
  from liveclip.weekly_material.core import Store
  from liveclip.weekly_material.monitor_collector import import_products
  with tempfile.TemporaryDirectory() as p:
   s=Store(Path(p));out=s.root/'kpi_evidence/top-only';out.mkdir(parents=True)
   r={'dimensions':{'qianchuan_product_id':{'Value':'10'},'qianchuan_product_name':{'ValueStr':'赢家'}},'metrics':{'stat_cost_for_roi2':{'Value':1},'total_pay_order_gmv_include_coupon_for_roi2':{'Value':10}}}
   d={'query':dict(advertiser_id=A,data_topic='OVERALL_ROI_PRODUCT_PRODUCT',start_time='2026-12-02 00:00:00',end_time='2026-12-02 23:59:59',dimensions=['qianchuan_product_id','qianchuan_product_name'],filters=[{'field':'qianchuan_product_id','operator':7,'values':['10']}],page=1),'response':{'code':0,'data':{'page_info':{'page':1,'total_number':1,'total_page':1},'rows':[r]}}}
   file=out/'api_1.json';file.write_text(json.dumps(d));import os;os.utime(file,(AT.timestamp(),AT.timestamp()))
   with patch('liveclip.weekly_material.monitor_collector.zeros',return_value={(A,'UNI_PROJECT')}):self.assertFalse(import_products(s,AT))
