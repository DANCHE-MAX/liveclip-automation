import unittest,tempfile,json
from pathlib import Path
from datetime import datetime,timedelta,timezone
from liveclip.weekly_material.account_products import read
class Tests(unittest.TestCase):
 def test_fresh_stale_missing_and_order(self):
  at=datetime(2026,12,7,11,tzinfo=timezone(timedelta(hours=8)));aid='1822285412789258'
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'data.json';self.assertEqual(read(at,p)['accounts'][aid]['products'],[])
   d={'date':'2026-12-07','accounts':{aid:{'status':'ready','observed_at':at.isoformat(),'products':[{'id':'123','name':'马甲','paid_orders':2,'gmv':798,'spend':100,'roi':7.98}]}}}
   p.write_text(json.dumps(d));self.assertEqual(read(at,p)['accounts'][aid]['products'][0]['paid_orders'],2)
   self.assertEqual(read(at+timedelta(minutes=31),p)['accounts'][aid]['products'],[])
   d['accounts'][aid]['products'].append({'id':'456','name':'开衫','paid_orders':3,'gmv':897,'spend':10,'roi':89.7});p.write_text(json.dumps(d))
   self.assertEqual(read(at,p)['accounts'][aid]['status'],'blocked')
 def test_wrong_day_never_current(self):
  at=datetime(2026,12,8,0,tzinfo=timezone(timedelta(hours=8)))
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'data.json';p.write_text(json.dumps({'date':'2026-12-07','accounts':{}}));self.assertTrue(all(not a['products'] for a in read(at,p)['accounts'].values()))
 def test_two_accounts_do_not_mix(self):
  at=datetime(2026,12,7,11,tzinfo=timezone(timedelta(hours=8)))
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'data.json';p.write_text(json.dumps({'date':'2026-12-07','accounts':{'1799551556946955':{'status':'ready','observed_at':at.isoformat(),'products':[{'id':'123','name':'不应混入','paid_orders':99,'gmv':999}]}}}))
   d=read(at,p);self.assertEqual(set(d['accounts']),{'1822285412789258','1809771121270858'});self.assertTrue(all(not a['products'] for a in d['accounts'].values()))
