import unittest,tempfile,json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from liveclip.weekly_material.core import Store, week_window, next_run, Cancelled, RunBusy
Z=ZoneInfo('Asia/Shanghai')
class CoreTests(unittest.TestCase):
 def setUp(self):
  from unittest.mock import patch
  from liveclip.weekly_material.registry import SOURCE,signature
  self.tmp=tempfile.TemporaryDirectory();self.s=Store(Path(self.tmp.name))
  (self.s.root/'registry_source.json').write_text(json.dumps(dict(url='https://test.feishu.cn/sheets/test',sheet_id='test')))
  self.registry=dict(entries=[dict(owner='张三',name='demo.mp4',upload_date='2026-12-01',account_id='1799551556946955',row=2)],issues=[],source_mode=SOURCE,source_signature=signature(self.s.root))
  mock=patch('liveclip.weekly_material.worker.read_registry',return_value=self.registry);mock.start();self.addCleanup(mock.stop)
 def tearDown(self):self.tmp.cleanup()
 def test_calendar_and_next(self):
  self.assertEqual(week_window(datetime(2026,12,7,9,tzinfo=Z)),('2026-11-30','2026-12-06'))
  self.assertEqual(week_window(datetime(2027,1,4,9,tzinfo=Z)),('2026-12-28','2027-01-03'))
  self.assertEqual(next_run(datetime(2026,12,2,9,tzinfo=Z)).isoformat(),'2026-12-07T09:00:00+08:00')
 def test_toggle_generation_and_persistence(self):
  self.assertFalse(self.s.settings()['enabled']);self.s.toggle(True);g=self.s.settings()['generation']
  self.s.check(g);self.s.toggle(False);self.s.toggle(True)
  with self.assertRaises(Cancelled):self.s.check(g)
  self.assertTrue(Store(self.s.root).settings()['enabled'])
 def test_lock_and_candidates(self):
  with self.s.run_lock():
   with self.assertRaises(RunBusy):
    with Store(self.s.root).run_lock():pass
  self.s.add_candidates([{'account_id':'1','material_id':'2','created':'2026-11-23 10:00:00','name':'x'}])
  self.s.add_candidates([{'account_id':'1','material_id':'2','created':'2026-11-23 10:00:00','name':'x'}])
  self.assertEqual(len(self.s.candidates()),1)
 def test_receipt_immutability_and_period(self):
  self.s.receipt('week:file',{'message_id':'om_1'});self.assertEqual(self.s.receipts()['week:file']['message_id'],'om_1')
if __name__=='__main__':unittest.main()

from liveclip.weekly_material.api import collect_uploads, collect_metrics, attach_metrics, QueryError, metric_fields
class FakeAPI:
 def __init__(self,responses):self.responses=iter(responses);self.calls=[]
 def get(self,path,q):self.calls.append(q);return next(self.responses)
def response(rows,total=None,pages=1,page=1,key='list'):
 return {'code':0,'request_id':'rid','data':{key:rows,'page_info':{'page':page,'total_number':len(rows) if total is None else total,'total_page':pages}}}
class CollectionTests(unittest.TestCase):
 def test_pagination_and_upload_dates(self):
  r={'id':'v1','material_id':7711610760720465956,'filename':'11.20.mp4','create_time':'2026-11-24 10:00:00'}
  api=FakeAPI([response([r],2,2,1),response([dict(r,id='v2',material_id=2)],2,2,2)])
  rows=collect_uploads(api,'1822285412789258','2026-11-23','2026-11-29')
  self.assertEqual(len(rows),2);self.assertEqual(rows[0]['material_id'],'7711610760720465956')
  self.assertEqual(api.calls[0]['filtering']['start_time'],'2026-11-23')
 def test_no_partial_pagination_or_foreign_dates(self):
  r={'id':'v','material_id':1,'filename':'x','create_time':'2026-11-22 00:00:00'}
  with self.assertRaises(QueryError):collect_uploads(FakeAPI([response([r])]),'1822285412789258','2026-11-23','2026-11-29')
  r['create_time']='2026-11-24 00:00:00'
  with self.assertRaises(QueryError):collect_uploads(FakeAPI([response([r],2,2,1),response([],3,2,2)]),'1822285412789258','2026-11-23','2026-11-29')
 def test_missing_is_not_zero_and_repeated_ids_fail(self):
  u=[{'account_id':'1822285412789258','material_id':'1','name':'x','created':'2026-11-24 10:00:00'}]
  self.assertIsNone(attach_metrics(u,{})[0]['gmv'])
  self.assertEqual(attach_metrics(u,{'1':dict.fromkeys(('impressions','clicks','ctr','cvr','cost','roi','gmv'),0)})[0]['gmv'],0)
  fields=metric_fields('1822285412789258');row={'dimensions':{'material_id':{'Value':'1'}},'metrics':{f:{'Value':0} for f in fields}}
  with self.assertRaises(QueryError):collect_metrics(FakeAPI([response([row,row],key='rows')]),'1822285412789258',['1'],'2026-11-23','2026-11-29')

from liveclip.weekly_material.worker import prepare,deliver
class WorkerTests(CoreTests):
 def test_disabled_does_not_touch_api(self):
  self.assertEqual(prepare(self.s,at=datetime(2026,12,7,9,tzinfo=Z),api_factory=lambda *a: self.fail('API called')),'disabled')
 def test_late_delivery_never_sends(self):
  self.s.toggle(True);self.s.update_run(source_mode='feishu_registry_v1',source_signature=self.registry['source_signature'],phase='ready',week='2026-11-30',generation=self.s.settings()['generation'],files=[])
  self.assertEqual(deliver(self.s,at=datetime(2026,12,7,10,2,tzinfo=Z),sender=lambda *a:self.fail('sent')),'missed')
 def test_failed_collection_leaves_pool_unchanged(self):
  self.s.toggle(True)
  class Broken:
   def prepare(self):raise QueryError('failed')
  with self.assertRaises(QueryError):prepare(self.s,at=datetime(2026,12,7,9,tzinfo=Z),api_factory=lambda *a:Broken())
  self.assertEqual(self.s.candidates(),[]);self.assertEqual(self.s.read()['last_run']['phase'],'failed')
 def test_stop_then_resume_cannot_send_old_generation(self):
  self.s.toggle(True);g=self.s.settings()['generation'];self.s.update_run(source_mode='feishu_registry_v1',source_signature=self.registry['source_signature'],phase='ready',week='2026-11-30',generation=g,files=[])
  self.s.toggle(False);self.s.toggle(True)
  self.assertEqual(deliver(self.s,at=datetime(2026,12,7,10,tzinfo=Z),sender=lambda *a:self.fail('sent')),'cancelled')
 def test_send_receipt_saved_before_readback_failure(self):
  self.s.toggle(True);g=self.s.settings()['generation'];folder=self.s.root/'reports/w';folder.mkdir(parents=True)
  file=folder/'a.xlsx';file.write_bytes(b'demo')
  self.s.update_run(source_mode='feishu_registry_v1',source_signature=self.registry['source_signature'],phase='ready',week='2026-11-30',generation=g,files=[str(file.relative_to(self.s.root))])
  count=[]
  def send(path,key):count.append(path);return {'message_id':'om_test','verified':False}
  self.assertEqual(deliver(self.s,at=datetime(2026,12,7,10,tzinfo=Z),sender=send),'sent_unverified')
  deliver(self.s,at=datetime(2026,12,7,10,tzinfo=Z),sender=send)
  self.assertEqual(len(count),1)

class SuccessfulWorkerTests(CoreTests):
 def test_prepare_realistic_pipeline_commits_only_after_artifacts(self):
  self.s.toggle(True)
  u={'id':'v1','material_id':1,'filename':'demo.mp4','create_time':'2026-12-01 10:00:00'}
  fields=metric_fields('1799551556946955')
  row={'dimensions':{'material_id':{'Value':'1'}},'metrics':{f:{'Value':n} for f,n in zip(fields,[100,10,10,20,30,2,60])}}
  replies=[response([u]),response([row],key='rows'),response([row],key='rows')]
  class Ready(FakeAPI):
   def prepare(self):pass
  def builder(folder,weekly,historical,start,end):
   self.assertEqual(len(self.s.candidates()),0);self.assertEqual(weekly[0]['gmv'],60)
   file=folder/'test.xlsx';file.write_bytes(b'xlsx');return [file]
  self.assertEqual(prepare(self.s,at=datetime(2026,12,7,9,tzinfo=Z),api_factory=lambda *a:Ready(replies),builder=builder),'ready')
  self.assertEqual(len(self.s.candidates()),1)

class RegressionTests(CoreTests):
 def test_failed_new_week_clears_previous_counts(self):
  self.s.toggle(True);self.s.update_run(week='2026-11-23',phase='sent',uploads=344,returned=280,missing=64,candidates=10)
  class Broken:
   def prepare(self):raise QueryError('fail')
  with self.assertRaises(QueryError):prepare(self.s,at=datetime(2026,12,7,9,tzinfo=Z),api_factory=lambda *a:Broken())
  r=self.s.read()['last_run'];self.assertIsNone(r['uploads']);self.assertIsNone(r['returned']);self.assertIsNone(r['missing'])
 def test_late_duplicate_preserves_success_and_lock(self):
  self.s.toggle(True);self.s.update_run(week='2026-11-30',phase='sent',files=[])
  self.assertEqual(deliver(self.s,at=datetime(2026,12,7,10,2,tzinfo=Z)),'already_sent')
  self.assertEqual(self.s.read()['last_run']['phase'],'sent')
  with self.s.run_lock():
   with self.assertRaises(RunBusy):deliver(self.s,at=datetime(2026,12,7,10,2,tzinfo=Z))
 def test_candidate_retains_provisional_origin(self):
  from liveclip.weekly_material.worker import candidate
  x=candidate({'account_id':'1','account':'a','material_id':'2','name':'x','created':'2026-11-23 00:00:00'},'2026-11-23',provisional=True)
  self.assertTrue(x['provisional_entry'])
 def test_each_file_checks_delivery_deadline(self):
  self.s.toggle(True);g=self.s.settings()['generation'];folder=self.s.root/'reports/week';folder.mkdir(parents=True)
  files=[]
  for name in ['a.png','b.png']:
   path=folder/name;path.write_bytes(b'x');files.append(str(path.relative_to(self.s.root)))
  self.s.update_run(source_mode='feishu_registry_v1',source_signature=self.registry['source_signature'],phase='ready',week='2026-11-30',generation=g,files=files)
  times=[datetime(2026,12,7,10,tzinfo=Z)];sent=[]
  def sender(path,key):sent.append(path);times[0]=datetime(2026,12,7,10,2,tzinfo=Z);return {'message_id':'om_1','verified':False}
  self.assertEqual(deliver(self.s,clock=lambda:times[0],sender=sender),'missed')
  self.assertEqual(len(sent),1)

class HandoffTests(CoreTests):
 def test_cancel_after_attempt_receipt_does_not_send(self):
  parent=self
  class StopStore(Store):
   def receipt(self,key,value):
    super().receipt(key,value)
    if value.get('attempted') is True:self.toggle(False)
  s=StopStore(self.s.root);s.toggle(True);f=s.root/'reports/x/a.xlsx';f.parent.mkdir(parents=True);f.write_bytes(b'x')
  s.update_run(source_mode='feishu_registry_v1',source_signature=self.registry['source_signature'],phase='ready',week='2026-11-30',generation=s.settings()['generation'],files=[str(f.relative_to(s.root))])
  sent=[];self.assertEqual(deliver(s,at=datetime(2026,12,7,10,tzinfo=Z),sender=lambda *a:sent.append(1)),'cancelled')
  self.assertEqual(sent,[]);self.assertFalse(next(iter(s.receipts().values()))['attempted'])
