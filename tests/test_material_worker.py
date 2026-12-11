import hashlib,json,tempfile,unittest
from pathlib import Path
from liveclip.material_worker import Queue, process, enqueue_report, ACCOUNT, PLAN

class Backend:
 def __init__(self):self.calls=[];self.present=False;self.fail=None
 def preflight(self,j):self.calls.append('preflight')
 def lookup(self,j):return {'id':'v1','material_id':'123','signature':j['md5'],'request_id':'get'} if self.present else None
 def upload(self,j):
  self.calls.append('upload');self.present=True
  if self.fail=='upload':raise TimeoutError()
  return {'code':0,'data':{'video_id':'v1'},'request_id':'up'}
 def tag(self,j):self.calls.append('tag');return {'status':'confirmed','readback':{'request_id':'tag'}}
 def detail(self,j):return {'ids':['old']+(['v1'] if 'append' in self.calls else []),'request_id':'detail'}
 def membership(self,j):return False
 def cover(self,j):
  self.calls.append('cover')
  if self.fail=='cover':raise TimeoutError()
  return 'cover1'
 def append(self,j):self.calls.append('append');return {'code':0,'request_id':'append'}

class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.q=Queue(self.root/'data/material_worker')
  self.file=self.root/'clip.mp4';self.file.write_bytes(b'verified clip');self.sha=hashlib.sha256(self.file.read_bytes()).hexdigest()
 def tearDown(self):self.tmp.cleanup()
 def job(self):return self.q.enqueue(self.file,self.sha,'review.json')
 def test_upload_tag_only_never_calls_plan_or_cover(self):
  key=self.job();self.q.update(key,operation='upload_tag_only');b=Backend()
  b.detail=lambda j:(_ for _ in ()).throw(AssertionError('plan accessed'))
  process(self.q,key,b)
  self.assertEqual(self.q.get(key)['status'],'tag_complete');self.assertNotIn('cover',b.calls);self.assertNotIn('append',b.calls)
  before=b.calls[:];process(self.q,key,b);self.assertEqual(before,b.calls)
 def test_duplicate_pins_once(self):
  key=self.job();self.assertEqual(key,self.job());self.file.unlink();self.assertTrue(Path(self.q.get(key)['path']).is_file());self.assertEqual(len(self.q.all()),1)
 def test_success_and_restart_no_calls(self):
  key=self.job();b=Backend();process(self.q,key,b);self.assertEqual(self.q.get(key)['status'],'complete');before=b.calls[:];process(Queue(self.q.root),key,b);self.assertEqual(before,b.calls)
 def test_upload_unknown_reconciles_without_reupload(self):
  key=self.job();b=Backend();b.fail='upload';process(self.q,key,b);process(self.q,key,b);self.assertEqual(b.calls.count('upload'),1);self.assertEqual(self.q.get(key)['status'],'complete')
 def test_cover_unknown_never_repeats(self):
  key=self.job();b=Backend();b.fail='cover';process(self.q,key,b);process(self.q,key,b);self.assertEqual(b.calls.count('cover'),1);self.assertNotIn('append',b.calls)
 def test_append_unknown_reconciles(self):
  key=self.job();b=Backend()
  def unknown(j):b.calls.append('append');raise TimeoutError()
  b.append=unknown;process(self.q,key,b);process(self.q,key,b);self.assertEqual(b.calls.count('append'),1);self.assertEqual(self.q.get(key)['status'],'complete')
 def test_changed_file_rejected(self):
  self.file.write_bytes(b'changed')
  with self.assertRaises(ValueError):self.job()
 def test_existing_membership_no_cover_or_append(self):
  key=self.job();b=Backend();b.present=True;b.membership=lambda j:True;process(self.q,key,b);self.assertNotIn('append',b.calls);self.assertNotIn('cover',b.calls)
 def test_scope_tamper(self):
  key=self.job();self.q.update(key,account='wrong');b=Backend();process(self.q,key,b);self.assertFalse(b.calls);self.assertNotEqual(self.q.get(key)['status'],'complete')
 def test_paused_plan_blocks_every_write(self):
  key=self.job();b=Backend()
  def paused(j):raise RuntimeError('plan paused')
  b.preflight=paused;process(self.q,key,b);self.assertEqual(b.calls,[]);self.assertEqual(self.q.get(key)['status'],'blocked')
 def test_missing_library_identity_blocks(self):
  key=self.job();b=Backend();b.lookup=lambda j:{'id':'v1','signature':j['md5']}
  process(self.q,key,b);self.assertNotIn('tag',b.calls);self.assertNotIn('append',b.calls)
 def test_unknown_append_not_in_plan_no_repeat(self):
  key=self.job();b=Backend();b.append=lambda j:(_ for _ in ()).throw(TimeoutError())
  process(self.q,key,b);self.assertTrue(self.q.get(key)['append_intent']);process(self.q,key,b);self.assertEqual(self.q.get(key)['status'],'blocked')
 def test_historical_report_not_admitted(self):
  (self.root/'config').mkdir();(self.root/'config/material_worker.json').write_text(json.dumps({'enabled':True,'account':ACCOUNT,'plan':PLAN,'activated_at':2000}))
  report=self.root/'report.json';report.write_text(json.dumps({'status':'complete','accepted':[{'generated_at':'1970-01-01T00:00:01+00:00'}]}))
  self.assertEqual(enqueue_report(self.root,report),[])
 def test_report_requires_verified_export(self):
  (self.root/'config').mkdir();(self.root/'config/material_worker.json').write_text(json.dumps({'enabled':True,'account':ACCOUNT,'plan':PLAN}))
  report=self.root/'report.json';report.write_text(json.dumps({'status':'complete','accepted':[{'final_path':str(self.file),'sha256':self.sha,'final_verification':{'status':'failed'}}]}))
  with self.assertRaises(ValueError):enqueue_report(self.root,report)
  self.assertFalse(self.q.all())
if __name__=='__main__':unittest.main()

class RejectionTests(Tests):
 def test_definite_rate_rejection_reconciles_then_retries_append(self):
  key=self.job();b=Backend();calls=[]
  def append(j):
   calls.append(1)
   if len(calls)==1:return {'code':40100,'request_id':'definite-rejection'}
   b.calls.append('append');return {'code':0,'request_id':'accepted'}
  b.append=append;process(self.q,key,b);process(self.q,key,b)
  self.assertEqual(self.q.get(key)['status'],'complete');self.assertEqual(len(calls),2)
  self.assertEqual(self.q.get(key)['rejected_attempts'][0]['response']['request_id'],'definite-rejection')
 def test_definite_rate_rejection_reconciles_then_retries_upload(self):
  key=self.job();b=Backend();calls=[];original=b.upload
  def upload(j):
   calls.append(1)
   return {'code':40100,'request_id':'upload-rejected'} if len(calls)==1 else original(j)
  b.upload=upload;process(self.q,key,b);process(self.q,key,b)
  self.assertEqual(self.q.get(key)['status'],'complete');self.assertEqual(len(calls),2)
 def test_rejected_without_request_id_stays_unknown(self):
  key=self.job();b=Backend();calls=[]
  def upload(j):calls.append(1);return {'code':40100}
  b.upload=upload;process(self.q,key,b);process(self.q,key,b);self.assertEqual(len(calls),1)

class LocalCancellationTests(Tests):
 def test_locally_prevented_append_is_not_an_unknown_platform_write(self):
  from liveclip.post_upload import WriteNotSent
  key=self.job();b=Backend()
  def cancelled(j):raise WriteNotSent('paused before transport')
  b.append=cancelled;process(self.q,key,b)
  self.assertFalse(self.q.get(key).get('append_intent'))
  b.append=lambda j:(b.calls.append('append') or {'code':0,'request_id':'append'})
  process(self.q,key,b);self.assertEqual(self.q.get(key)['status'],'complete')
