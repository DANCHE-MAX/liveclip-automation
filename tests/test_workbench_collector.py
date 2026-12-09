import unittest
from datetime import datetime
from decimal import Decimal
from liveclip.weekly_material.core import ACCOUNTS,TZ
from liveclip.weekly_material.kpi_collector import summarize,parse_rows

AT=datetime(2026,12,2,10,tzinfo=TZ)
def group(account,scene,gmv=0,spend=0,products=None):
 return dict(account=account,scene=scene,gmv=gmv,spend=spend,products=products)
def all_groups():
 return [group(a,s,products=[] if s!='live' else None) for a in ACCOUNTS for s in ('live','product','site')]
class CollectorTests(unittest.TestCase):
 def test_all_accounts_and_scenes_required(self):
  groups=all_groups();groups[0].update(gmv=100,spend=10)
  d=summarize(groups,AT)
  self.assertEqual(d['gmv'],100);self.assertEqual(d['spend'],10)
  self.assertIsNone(d['top_sales_product'])
  self.assertIsNone(summarize(groups[:-1],AT)['gmv'])
 def test_product_merge_across_scenes_accounts(self):
  groups=all_groups()
  groups[1].update(gmv=20,spend=5,products=[dict(id='10',name='A',gmv=20,spend=5)])
  groups[5].update(gmv=30,spend=3,products=[dict(id='10',name='A',gmv=30,spend=3)])
  groups[4].update(gmv=40,spend=7,products=[dict(id='11',name='B',gmv=40,spend=7)])
  d=summarize(groups,AT)
  self.assertEqual(d['gmv'],90);self.assertEqual(d['top_sales_product']['gmv'],50)
  self.assertEqual(d['top_spend_product']['id'],'10')
 def test_mismatch_blocks_products_but_retains_totals(self):
  groups=all_groups();groups[1].update(gmv=20,spend=5,products=[])
  d=summarize(groups,AT)
  self.assertEqual(d['gmv'],20);self.assertIsNone(d['top_sales_product'])
 def test_duplicate_scope_and_nonfinite_rejected(self):
  with self.assertRaises(ValueError):summarize(all_groups()+[all_groups()[0]],AT)
  groups=all_groups();groups[0]['gmv']=float('nan')
  with self.assertRaises(ValueError):summarize(groups,AT)
 def test_missing_rows_never_zero_and_bad_metrics_rejected(self):
  self.assertIsNone(parse_rows([], 'stat_cost'))
  row={'metrics':{'stat_cost':{'Value':0},'total_pay_order_gmv_include_coupon_for_roi2':{'Value':5}}}
  self.assertEqual(parse_rows([row],'stat_cost'),dict(gmv=Decimal(5),spend=Decimal(0)))
  row['metrics']['stat_cost']['Value']=True
  with self.assertRaises(ValueError):parse_rows([row],'stat_cost')

class SnapshotSafetyTests(unittest.TestCase):
 def test_busy_lock_does_not_start_second_request(self):
  import tempfile
  from pathlib import Path
  from liveclip.weekly_material.kpi_collector import run_lock
  with tempfile.TemporaryDirectory() as p:
   with run_lock(Path(p)):
    with self.assertRaises(RuntimeError):
     with run_lock(Path(p)):pass
 def test_failed_refresh_preserves_last_snapshot_and_settings(self):
  import tempfile,json
  from pathlib import Path
  from liveclip.weekly_material.core import Store
  from liveclip.weekly_material.kpi_collector import refresh
  class FailingAPI:
   def __init__(self,*args):pass
   def prepare(self):raise RuntimeError('private transport error')
  with tempfile.TemporaryDirectory() as p:
   s=Store(Path(p));before=s.settings();cache=s.root/'workbench_kpis.json';cache.write_text('{"previous":true}')
   with self.assertRaises(RuntimeError):refresh(s,FailingAPI)
   self.assertEqual(json.loads(cache.read_text()),{'previous':True});self.assertEqual(s.settings(),before)
   status=json.loads((s.root/'kpi_status.json').read_text());self.assertEqual(status['phase'],'failed');self.assertNotIn('private',str(status))

class QueryFailureTests(unittest.TestCase):
 def test_api_errors_remain_visible_in_snapshot(self):
  groups=all_groups()
  for g in groups:g.update(gmv=None,spend=None,error='QueryError')
  d=summarize(groups,AT)
  self.assertEqual(d['query_failures'],6)
  self.assertEqual(d['coverage'][0]['error'],'QueryError')
 def test_all_requests_failed_preserves_cache_and_marks_failure(self):
  import tempfile,json
  from pathlib import Path
  from liveclip.weekly_material.core import Store
  from liveclip.weekly_material.kpi_collector import refresh
  class RejectedAPI:
   def __init__(self,*args):pass
   def prepare(self):pass
   def get(self,*args):return {'code':40100,'message':'rejected'}
  with tempfile.TemporaryDirectory() as p:
   s=Store(Path(p));cache=s.root/'workbench_kpis.json';cache.write_text('{"previous":true}')
   refresh(s,RejectedAPI)
   self.assertEqual(json.loads((s.root/'kpi_status.json').read_text())['phase'],'failed')
   self.assertEqual(json.loads(cache.read_text()),{'previous':True})

class RefreshTimingTests(unittest.TestCase):
 def test_restart_waits_only_until_previous_refresh_cadence(self):
  import tempfile,json
  from pathlib import Path
  from datetime import timedelta
  from liveclip.weekly_material.kpi_collector import initial_delay
  with tempfile.TemporaryDirectory() as p:
   root=Path(p);(root/'workbench_kpis.json').write_text(json.dumps({'date':AT.date().isoformat()}))
   (root/'kpi_status.json').write_text(json.dumps({'phase':'partial','started_at':AT.isoformat(),'finished_at':(AT+timedelta(minutes=8)).isoformat()}))
   self.assertEqual(initial_delay(root,AT+timedelta(minutes=10)),300)

class EmptySceneTests(unittest.TestCase):
 def test_empty_plan_report_requires_explicit_product_zero_before_total(self):
  from liveclip.weekly_material.kpi_collector import collect
  class API:
   def get(self,path,q):
    empty=q['data_topic'] in ('OVERALL_ROI_PRODUCT_PROJECT','SITE_PROMOTION_PRODUCT_AD')
    row={'metrics':{q['metrics'][0]:{'Value':0},q['metrics'][1]:{'Value':0}}}
    return {'code':0,'data':{'page_info':{'page':1,'total_number':0 if empty else 1,'total_page':0 if empty else 1},'rows':[] if empty else [row]}}
  d=collect(API(),AT,lambda:None)
  self.assertEqual(d['gmv'],0);self.assertEqual(d['spend'],0)

class AccountTotalsTests(unittest.TestCase):
 def test_official_account_aggregation_covers_both_goals_and_scenes(self):
  from liveclip.weekly_material.kpi_collector import collect_account_totals
  calls=[]
  class API:
   def get(self,path,q):
    calls.append(q)
    return {'code':0,'data':{'stat_cost_for_roi2':2,'total_pay_order_gmv_include_coupon_for_roi2':10}}
  d=collect_account_totals(API(),AT,lambda:None)
  self.assertEqual(d['gmv'],40);self.assertEqual(d['spend'],8);self.assertEqual(len(calls),4)
  self.assertEqual({q['marketing_goal'] for q in calls},{'ALL'})
  self.assertEqual({q['adlab_scene'] for q in calls},{'OVERALL_PROJECT','UNI_PROJECT'})
  self.assertEqual({q['order_platform'] for q in calls},{'QIANCHUAN'})
 def test_account_error_never_becomes_zero(self):
  from liveclip.weekly_material.kpi_collector import collect_account_totals
  class API:
   def get(self,*args):return {'code':40001,'message':'denied'}
  d=collect_account_totals(API(),AT,lambda:None)
  self.assertIsNone(d['gmv']);self.assertEqual(d['query_failures'],4)

class ProductRankingTests(unittest.TestCase):
 def test_complete_pages_and_same_sku_across_scenes_are_merged(self):
  from liveclip.weekly_material.kpi_collector import product_rankings
  calls=[]
  class API:
   def get(self,path,q):
    calls.append(q)
    pid='11' if q['page']==2 else '10';cost='stat_cost' if q['data_topic'].startswith('SITE') else 'stat_cost_for_roi2'
    row={'dimensions':{'qianchuan_product_id':{'Value':pid},'qianchuan_product_name':{'ValueStr':'商品'+pid}},'metrics':{cost:{'Value':5 if pid=='10' else 8},'total_pay_order_gmv_include_coupon_for_roi2':{'Value':30 if pid=='10' else 50}}}
    return {'code':0,'data':{'page_info':{'page':q['page'],'total_number':2,'total_page':2},'rows':[row]}}
  d=product_rankings(API(),AT,lambda:None)
  self.assertEqual(len(calls),4);self.assertEqual(d['top_sales_product']['id'],'11');self.assertEqual(d['top_sales_product']['gmv'],100)
  self.assertEqual({q['advertiser_id'] for q in calls},{'1822285412789258'})
  self.assertEqual(d['product_scope'],'lj-推商品 · 商品推广')
 def test_incomplete_pagination_never_returns_winner(self):
  from liveclip.weekly_material.kpi_collector import product_rankings
  class API:
   def get(self,path,q):return {'code':0,'data':{'page_info':{'page':1,'total_number':2,'total_page':1},'rows':[]}}
  with self.assertRaises(Exception):product_rankings(API(),AT,lambda:None)

class IntegratedSnapshotTests(unittest.TestCase):
 def test_refresh_produces_ready_scope_validated_home_without_changing_weekly_switch(self):
  import tempfile
  from pathlib import Path
  from liveclip.weekly_material.core import Store,now
  from liveclip.weekly_material.kpi_collector import refresh,ACCOUNT_REPORT
  from liveclip.weekly_material.workbench import kpis
  class API:
   def __init__(self,*args):pass
   def prepare(self):pass
   def get(self,path,q):
    if path==ACCOUNT_REPORT:
     zero=q['adlab_scene']=='UNI_PROJECT'
     return {'code':0,'data':{'stat_cost_for_roi2':0 if zero else 2,'total_pay_order_gmv_include_coupon_for_roi2':0 if zero else 20}}
    row={'dimensions':{'qianchuan_product_id':{'Value':'10'},'qianchuan_product_name':{'ValueStr':'已核验商品'}},'metrics':{'stat_cost_for_roi2':{'Value':2},'total_pay_order_gmv_include_coupon_for_roi2':{'Value':20}}}
    return {'code':0,'data':{'page_info':{'page':1,'total_number':1,'total_page':1},'rows':[row]}}
  with tempfile.TemporaryDirectory() as p:
   s=Store(Path(p));before=s.settings();refresh(s,API);d=kpis(s.root/'workbench_kpis.json',now())
   self.assertEqual(d['status'],'ready');self.assertEqual(d['gmv'],40);self.assertEqual(d['spend'],4)
   self.assertEqual(d['top_sales_product']['name'],'已核验商品');self.assertEqual(d['product_scope'],'lj-推商品 · 商品推广')
   self.assertEqual(s.settings(),before)

class UnknownProductSceneTests(unittest.TestCase):
 def test_unknown_aggregate_plus_empty_detail_cannot_be_excluded(self):
  from liveclip.weekly_material.kpi_collector import product_rankings
  coverage=[dict(account='1822285412789258',scene='OVERALL_PROJECT',gmv=None,spend=None),dict(account='1822285412789258',scene='UNI_PROJECT',gmv=10,spend=1)]
  class API:
   def get(self,path,q):
    empty=q['data_topic'].startswith('OVERALL')
    row={'dimensions':{'qianchuan_product_id':{'Value':'10'},'qianchuan_product_name':{'ValueStr':'商品'}},'metrics':{'stat_cost':{'Value':1},'total_pay_order_gmv_include_coupon_for_roi2':{'Value':10}}}
    return {'code':0,'data':{'page_info':{'page':1,'total_number':0 if empty else 1,'total_page':0 if empty else 1},'rows':[] if empty else [row]}}
  with self.assertRaises(Exception):product_rankings(API(),AT,lambda:None,coverage)

class ProductFallbackTests(unittest.TestCase):
 def test_cached_product_timestamp_and_failure_survive_partial_refresh(self):
  import tempfile,json
  from pathlib import Path
  from liveclip.weekly_material.kpi_collector import cached_products
  with tempfile.TemporaryDirectory() as p:
   root=Path(p);out=root/'kpi_evidence/previous';out.mkdir(parents=True)
   old=dict(date=AT.date().isoformat(),observed_at=AT.isoformat(),product_scope='lj-推商品 · 商品推广',product_accounts=['1822285412789258'],top_sales_product=dict(id='10',name='A',gmv=20),top_spend_product=dict(id='11',name='B',spend=3))
   (out/'snapshot.json').write_text(json.dumps(old))
   from datetime import timedelta
   found=cached_products(root,AT+timedelta(minutes=40));self.assertEqual(found['product_observed_at'],AT.isoformat());self.assertEqual(found['top_sales_product']['gmv'],20)
   self.assertIsNone(cached_products(root,AT+timedelta(minutes=91)))

class RankedHeadTests(unittest.TestCase):
 def test_catalog_growth_between_metric_requests_does_not_invalidate_atomic_top_queries(self):
  from liveclip.weekly_material.kpi_collector import product_rankings,GMV
  calls=[];coverage=[dict(account='1822285412789258',scene='OVERALL_PROJECT',gmv=1000,spend=100),dict(account='1822285412789258',scene='UNI_PROJECT',gmv=0,spend=0)]
  class API:
   def get(self,path,q):
    calls.append(q)
    if q.get('filters'):
     ids=q['filters'][0]['values'];rows=[{'dimensions':{'qianchuan_product_id':{'Value':i},'qianchuan_product_name':{'ValueStr':'商品'+i}}} for i in ids]
     return {'code':0,'data':{'page_info':{'page':1,'total_number':len(rows),'total_page':1},'rows':rows}}
    metric=q['order_by'][0]['field'];base=20 if metric==GMV else 40
    rows=[{'dimensions':{'qianchuan_product_id':{'Value':str(base+i)}},'metrics':{metric:{'Value':100-i}}} for i in range(10)]
    return {'code':0,'data':{'page_info':{'page':1,'total_number':285 if metric==GMV else 286,'total_page':29},'rows':rows}}
  d=product_rankings(API(),AT,lambda:None,coverage)
  self.assertEqual(d['top_sales_product']['id'],'20');self.assertEqual(d['top_spend_product']['id'],'40')
  self.assertEqual(len(calls),3);self.assertTrue(all(q.get('page',1)==1 for q in calls));self.assertEqual(d['ranking_method'],'platform_sorted_head')
 def test_out_of_order_or_truncated_head_is_rejected(self):
  from liveclip.weekly_material.kpi_collector import sorted_product_head,GMV
  class API:
   def get(self,*args):return {'code':0,'data':{'page_info':{'page':1,'total_number':2,'total_page':1},'rows':[{'dimensions':{'qianchuan_product_id':{'Value':'10'}},'metrics':{GMV:{'Value':1}}},{'dimensions':{'qianchuan_product_id':{'Value':'11'}},'metrics':{GMV:{'Value':2}}}]}}
  with self.assertRaises(Exception):sorted_product_head(API(),{},GMV)

class MultiSceneRankingTests(unittest.TestCase):
 def test_two_active_scenes_are_merged_instead_of_picking_individual_scene_winners(self):
  from liveclip.weekly_material.kpi_collector import product_rankings,GMV
  coverage=[dict(account='1822285412789258',scene='OVERALL_PROJECT',gmv=130,spend=13),dict(account='1822285412789258',scene='UNI_PROJECT',gmv=50,spend=5)];calls=[]
  class API:
   def get(self,path,q):
    calls.append(q);overall=q['data_topic'].startswith('OVERALL');cost='stat_cost_for_roi2' if overall else 'stat_cost'
    rows=[{'dimensions':{'qianchuan_product_id':{'Value':pid},'qianchuan_product_name':{'ValueStr':'商品'+pid}},'metrics':{GMV:{'Value':gmv},cost:{'Value':gmv/10}}} for pid,gmv in [('10',80 if overall else 0),('11',50)]]
    return {'code':0,'data':{'page_info':{'page':1,'total_number':2,'total_page':1},'rows':rows}}
  d=product_rankings(API(),AT,lambda:None,coverage)
  self.assertEqual(d['top_sales_product']['id'],'11');self.assertEqual(d['top_sales_product']['gmv'],100);self.assertTrue(all(not q['order_by'] for q in calls))
