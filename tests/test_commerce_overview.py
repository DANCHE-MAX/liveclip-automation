import unittest,json,tempfile
from pathlib import Path
from datetime import datetime,timedelta,timezone
from liveclip.weekly_material.commerce_overview import read,ACCOUNTS
class Tests(unittest.TestCase):
 def test_full_scope_and_partial_failure(self):
  at=datetime(2026,12,8,10,tzinfo=timezone(timedelta(hours=8)))
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'totals.json'
   d={'date':at.date().isoformat(),'phase':'ready','accounts':{a:{'status':'ready','observed_at':at.isoformat(),'gmv':100,'spend':10,'coverage':[{'scene':s} for s in ('OVERALL_PROJECT','UNI_PROJECT')]} for a in ACCOUNTS}}
   p.write_text(json.dumps(d));r=read(at,p);self.assertEqual(r['gmv'],300);self.assertEqual(r['spend'],30)
   self.assertNotIn('1799551556946955',r['accounts'])
   d['accounts'][next(iter(ACCOUNTS))]['status']='blocked'
   p.write_text(json.dumps(d));self.assertIsNone(read(at,p)['gmv'])
 def test_stale_and_invalid_are_not_zero(self):
  at=datetime(2026,12,8,10,tzinfo=timezone(timedelta(hours=8)))
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'totals.json';self.assertIsNone(read(at,p)['gmv'])
   d={'date':at.date().isoformat(),'accounts':{a:{'status':'ready','observed_at':at.isoformat(),'gmv':0,'spend':0,'coverage':[{'scene':s} for s in ('OVERALL_PROJECT','UNI_PROJECT')]} for a in ACCOUNTS}}
   p.write_text(json.dumps(d));self.assertEqual(read(at,p)['gmv'],0);self.assertIsNone(read(at+timedelta(minutes=31),p)['gmv'])
   d['accounts'][next(iter(ACCOUNTS))]['gmv']=True;p.write_text(json.dumps(d));self.assertIsNone(read(at,p)['gmv'])
 def test_leaders_independent_of_plan_data_and_expire(self):
  from liveclip.weekly_material.commerce_overview import apply_leaders
  at=datetime(2026,12,8,10,tzinfo=timezone(timedelta(hours=8)))
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp)/'leaders.json';d={'date':at.date().isoformat(),'status':'ready','accounts':list(ACCOUNTS),'coverage':{a:{'observed_at':at.isoformat(),'scenes':[{'scene':s,'complete':True} for s in ('OVERALL_PROJECT','UNI_PROJECT')]} for a in ACCOUNTS},'top_sales_product':{'id':'99','name':'商品','gmv':210,'spend':5},'top_spend_product':{'id':'88','name':'无订单商品','gmv':0,'spend':150}}
   p.write_text(json.dumps(d));m={};apply_leaders(m,at,p);self.assertEqual(m['top_sales_product']['gmv'],210)
   m={};apply_leaders(m,at+timedelta(minutes=31),p);self.assertIsNone(m.get('top_sales_product'))
   del d['coverage'][next(iter(ACCOUNTS))];p.write_text(json.dumps(d));m={};apply_leaders(m,at,p);self.assertIsNone(m.get('top_sales_product'))
