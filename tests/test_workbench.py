import unittest,tempfile,json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from liveclip.weekly_material.workbench import kpis,next_occurrence,build
from liveclip.weekly_material.core import Store
Z=ZoneInfo('Asia/Shanghai');AT=datetime(2026,12,2,11,20,tzinfo=Z)
class WorkbenchTests(unittest.TestCase):
 def test_missing_old_and_wrong_scope_not_zero(self):
  with tempfile.TemporaryDirectory() as p:
   path=Path(p)/'kpis.json';self.assertIsNone(kpis(path,AT)['gmv'])
   path.write_text(json.dumps({'date':'2026-12-01','accounts':['1799551556946955','1822285412789258'],'gmv':100,'spend':20}))
   self.assertIsNone(kpis(path,AT)['gmv']);self.assertEqual(kpis(path,AT)['status'],'stale')
   path.write_text(json.dumps({'date':'2026-12-02','accounts':['wrong'],'gmv':100,'spend':20}))
   self.assertIsNone(kpis(path,AT)['gmv'])
 def test_zero_retained_and_bad_number_rejected(self):
  with tempfile.TemporaryDirectory() as p:
   path=Path(p)/'kpis.json';x={'date':'2026-12-02','accounts':['1799551556946955','1822285412789258'],'observed_at':AT.isoformat(),'gmv':0,'spend':0,'source':'test fixture'}
   path.write_text(json.dumps(x));self.assertEqual(kpis(path,AT)['gmv'],0)
   x['gmv']=True;path.write_text(json.dumps(x));self.assertIsNone(kpis(path,AT)['gmv'])
 def test_schedule(self):
  self.assertEqual(next_occurrence('FREQ=WEEKLY;BYDAY=MO;BYHOUR=9;BYMINUTE=0',AT),'2026-12-07T09:00:00+08:00')
  self.assertEqual(next_occurrence('FREQ=HOURLY;BYMINUTE=40',AT),'2026-12-02T11:40:00+08:00')
  self.assertIsNone(next_occurrence('unrecognized',AT))
 def test_home_snapshot_without_sources(self):
  with tempfile.TemporaryDirectory() as p:
   root=Path(p);s=Store(root/'state');d=build(s,root,root/'automations',at=AT)
   self.assertEqual(len(d['modules']),4);self.assertIsNone(d['kpis']['gmv']);self.assertEqual(d['tasks'],[])
if __name__=='__main__':unittest.main()

class WorkbenchEdgeTests(unittest.TestCase):
 def test_bad_scope_types_and_naive_timestamp(self):
  with tempfile.TemporaryDirectory() as p:
   path=Path(p)/'kpis.json';base={'date':'2026-12-02','accounts':['1799551556946955',1],'observed_at':AT.isoformat(),'source':'fixture','gmv':10,'spend':1}
   path.write_text(json.dumps(base));self.assertIsNone(kpis(path,AT)['gmv'])
   base['accounts']=['1799551556946955','1822285412789258'];base['observed_at']='2026-12-02T11:20:00';path.write_text(json.dumps(base));self.assertIsNone(kpis(path,AT)['gmv'])
 def test_unsupported_schedule_not_invented(self):
  self.assertIsNone(next_occurrence('FREQ=HOURLY;COUNT=1;BYMINUTE=40',AT))

class WorkbenchRunStateTests(unittest.TestCase):
 def test_stopped_worker_not_reported_running(self):
  with tempfile.TemporaryDirectory() as p:
   root=Path(p);s=Store(root/'state');s.update_run(phase='sending',week='2026-11-30')
   data=build(s,root,root/'automations',at=AT)
   self.assertIn('中断',data['modules'][0]['facts'][0])
   s.update_run(phase='no_data');data=build(s,root,root/'automations',at=AT)
   self.assertEqual(data['modules'][0]['facts'][0],'暂无可排名数据')

class WorkbenchCollectionStatusTests(unittest.TestCase):
 def test_home_uses_three_account_collector_not_weekly_cache(self):
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as p:
   root=Path(p);s=Store(root/'state')
   metric={'status':'partial','note':'KOC1采集中','collection':{'phase':'querying'},'gmv':None,'spend':None}
   with patch('liveclip.weekly_material.workbench.commerce_overview',return_value=metric):
    result=build(s,root,root/'automations',at=AT)
   self.assertEqual(result['collection']['phase'],'querying')
   self.assertIn('0858',result['scope']);self.assertIn('2759',result['scope']);self.assertNotIn('直播',result['scope'])
   self.assertIsNone(result['kpis']['gmv'])

class ProductScopeTests(unittest.TestCase):
 def test_product_scope_must_be_lj_only(self):
  with tempfile.TemporaryDirectory() as p:
   path=Path(p)/'k.json';d={'date':'2026-12-02','accounts':['1799551556946955','1822285412789258'],'observed_at':AT.isoformat(),'source':'official','gmv':1,'spend':1,'top_sales_product':{'id':'10','name':'商品','gmv':1},'product_accounts':['wrong'],'product_scope':'lj-推商品 · 商品推广'}
   path.write_text(json.dumps(d));self.assertIsNone(kpis(path,AT)['top_sales_product'])
   d['product_accounts']=['1822285412789258'];path.write_text(json.dumps(d));self.assertEqual(kpis(path,AT)['product_scope'],'lj-推商品 · 商品推广')

class ProductTimestampTests(unittest.TestCase):
 def test_last_verified_products_keep_original_time_and_expire_independently(self):
  from datetime import timedelta
  with tempfile.TemporaryDirectory() as p:
   path=Path(p)/'k.json';old=(AT-timedelta(minutes=40)).isoformat()
   d={'date':AT.date().isoformat(),'accounts':['1799551556946955','1822285412789258'],'observed_at':AT.isoformat(),'source':'official','gmv':100,'spend':10,'product_scope':'lj-推商品 · 商品推广','product_accounts':['1822285412789258'],'product_observed_at':old,'product_state':'cached','top_sales_product':{'id':'10','name':'A','gmv':20},'top_spend_product':{'id':'11','name':'B','spend':3},'notes':['本轮商品更新未完成；显示上次核验结果']}
   path.write_text(json.dumps(d));k=kpis(path,AT);self.assertEqual(k['product_observed_at'],old);self.assertEqual(k['product_state'],'cached');self.assertEqual(k['status'],'partial')
   d['product_observed_at']=(AT-timedelta(minutes=91)).isoformat();path.write_text(json.dumps(d));k=kpis(path,AT);self.assertIsNone(k['top_sales_product']);self.assertEqual(k['gmv'],100)

class IndependentFreshnessTests(unittest.TestCase):
 def test_fresh_product_result_does_not_depend_on_account_snapshot_freshness(self):
  from datetime import timedelta
  with tempfile.TemporaryDirectory() as p:
   path=Path(p)/'k.json';path.write_text(json.dumps({'date':AT.date().isoformat(),'accounts':['1799551556946955','1822285412789258'],'observed_at':(AT-timedelta(minutes=40)).isoformat(),'source':'official','gmv':100,'spend':10,'product_scope':'lj-推商品 · 商品推广','product_accounts':['1822285412789258'],'product_observed_at':AT.isoformat(),'top_sales_product':{'id':'10','name':'A','gmv':20},'top_spend_product':{'id':'11','name':'B','spend':3}}))
   d=kpis(path,AT);self.assertIsNone(d['gmv']);self.assertEqual(d['top_sales_product']['name'],'A')
