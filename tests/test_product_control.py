import unittest,tempfile,json
from pathlib import Path
from datetime import datetime,timezone,timedelta
from liveclip.weekly_material.product_control import read,IDS
class Tests(unittest.TestCase):
 def test_valid_stale_and_scope(self):
  at=datetime(2026,12,7,12,tzinfo=timezone(timedelta(hours=8)))
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'snapshot.json'
   self.assertEqual(read(at,p)['rows'],[])
   d={'schema_version':1,'account':'1862361417802759','rows':[{'plan_id':pid,'observed_at':at.isoformat(),'spend':0,'data_status':'ready'} for pid in IDS]}
   p.write_text(json.dumps(d));self.assertEqual(read(at,p)['rows'][0]['spend'],0)
   self.assertIsNone(read(at+timedelta(minutes=31),p)['rows'][0]['spend'])
   self.assertIsNone(read(at+timedelta(days=1),p)['rows'][0]['spend'])
   d['account']='wrong';p.write_text(json.dumps(d));self.assertEqual(read(at,p)['rows'],[])
 def test_plan_data_expiry_and_control_separation(self):
  from liveclip.weekly_material.product_control import attach_plans,PRODUCTS
  at=datetime(2026,12,7,12,tzinfo=timezone(timedelta(hours=8)))
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'plans.json';pid=next(iter(PRODUCTS));product=PRODUCTS[pid]
   path.write_text(json.dumps({'account':'1862361417802759','date':'2026-12-07','observed_at':at.isoformat(),'complete':True,'products':{product:[{'plan_id':'123','controlled':False,'observed_at':at.isoformat(),'spend':0,'data_status':'ready'}]}}))
   d={'rows':[{'plan_id':pid}]};attach_plans(d,at,path);self.assertEqual(d['rows'][0]['plans'][0]['spend'],0);self.assertFalse(d['rows'][0]['plans'][0]['controlled'])
   attach_plans(d,at+timedelta(minutes=31),path);self.assertIsNone(d['rows'][0]['plans'][0]['spend']);self.assertFalse(d['rows'][0]['inventory_fresh'])
 def test_failed_inventory_retains_historical_identity_without_metrics(self):
  from liveclip.weekly_material.product_control import attach_plans,PRODUCTS
  at=datetime(2026,12,7,12,tzinfo=timezone(timedelta(hours=8)))
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'plans.json';pid=next(iter(PRODUCTS));product=PRODUCTS[pid]
   path.write_text(json.dumps({'account':'1862361417802759','products':{},'complete':False,'error':'api_code_40100'}))
   path.with_name('plans.last_complete.json').write_text(json.dumps({'account':'1862361417802759','products':{product:[{'plan_id':'123','observed_at':at.isoformat(),'spend':100}]}}))
   d={'rows':[{'plan_id':pid}]};attach_plans(d,at,path);r=d['rows'][0]['plans'][0]
   self.assertEqual(r['plan_id'],'123');self.assertTrue(r['historical']);self.assertIsNone(r['spend']);self.assertFalse(d['rows'][0]['inventory_complete'])
