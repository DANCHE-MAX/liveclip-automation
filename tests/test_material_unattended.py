import fcntl, hashlib, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from liveclip.material_worker import Queue, ACCOUNT, PLAN, job_admitted

class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);(self.root/'config').mkdir()
  self.q=Queue(self.root/'data/material_worker');p=self.root/'clip.mp4';p.write_bytes(b'approved');self.key=self.q.enqueue(p,hashlib.sha256(b'approved').hexdigest(),'proof')
  self.cfg={'enabled':True,'account':ACCOUNT,'plan':PLAN,'active_keys':[self.key],'production_only':True,'production_active_keys':[], 'unattended':{'version':1,'enabled':True,'authorization':'user requested authorized backlog and future clips'}}
  self.put(self.cfg)
 def put(self,c): (self.root/'config/material_worker.json').write_text(json.dumps(c))
 def test_authorized_backlog_is_admitted_but_isolation_and_unknown_are_not(self):
  self.assertTrue(job_admitted(self.cfg,self.q.get(self.key)))
  self.assertFalse(job_admitted(self.cfg|{'isolated_keys':[self.key]},self.q.get(self.key)))
  self.assertFalse(job_admitted(self.cfg|{'active_keys':[]},self.q.get(self.key)))
  self.assertFalse(job_admitted(self.cfg|{'unattended':{}},self.q.get(self.key)))
 def test_existing_lock_prevents_takeover_without_touching_config(self):
  from liveclip.material_unattended import try_worker_lock
  p=self.q.root/'worker.lock';before=(self.root/'config/material_worker.json').read_bytes()
  with p.open('a') as owner:
   fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
   with try_worker_lock(self.root) as acquired:self.assertFalse(acquired)
  self.assertEqual(before,(self.root/'config/material_worker.json').read_bytes())
  with try_worker_lock(self.root) as acquired:self.assertTrue(acquired)
 def test_activation_is_once_and_preserves_later_user_pause(self):
  from liveclip.material_unattended import activate
  request={'version':1,'id':'test-request','account':ACCOUNT,'plan':PLAN,'authorization':'user requested automation'}
  (self.root/'config/material_unattended_request.json').write_text(json.dumps(request))
  activate(self.root);c=json.loads((self.root/'config/material_worker.json').read_text());self.assertEqual(c['unattended']['request_id'],'test-request')
  c.update(enabled=False,hold_reason='user_pause');self.put(c);activate(self.root)
  self.assertFalse(json.loads((self.root/'config/material_worker.json').read_text())['enabled'])
 def test_hold_recovery_continues_after_three_failures_but_backoff_is_persistent(self):
  from liveclip.material_unattended import recover_hold
  self.put(self.cfg|{'enabled':False,'hold_reason':'platform_40100_readback'})
  calls=[]
  class B:
   def readonly_preflight(inner,j):calls.append(j['account']);raise RuntimeError('temporary platform failure')
  now=1000
  for _ in range(4):
   r=recover_hold(self.root,self.q,B(),now=now);self.assertEqual(r['status'],'cooling')
   recover_hold(self.root,self.q,B(),now=now+1);now=r['next_at']
  self.assertEqual(len(calls),4)
  class Good:
   def readonly_preflight(inner,j):return {'ad_id':PLAN,'request_id':'official','ids':[],'opt_status':'ENABLE','status':'LIVE_ROOM_OFF','marketing_goal':'LIVE_PROM_GOODS'}
  self.assertEqual(recover_hold(self.root,self.q,Good(),now=now)['status'],'recovered')
  self.assertTrue(json.loads((self.root/'config/material_worker.json').read_text())['enabled'])
 def test_manual_pause_empty_queue_and_control_hold_never_reenable(self):
  from liveclip.material_unattended import recover_hold
  class Forbidden:
   def readonly_preflight(inner,j):self.fail('must not poll')
  self.put(self.cfg|{'enabled':False,'hold_reason':'user_pause'});recover_hold(self.root,self.q,Forbidden(),now=1000)
  self.put(self.cfg|{'enabled':False,'hold_reason':'platform_40100_readback','active_keys':[]});recover_hold(self.root,self.q,Forbidden(),now=1000)
  self.assertFalse(json.loads((self.root/'config/material_worker.json').read_text())['enabled'])
 def test_failure_backoff_and_fair_queue_selection(self):
  from liveclip.material_unattended import record_result,select_job
  p=self.root/'second';p.write_bytes(b'second');other=self.q.enqueue(p,hashlib.sha256(b'second').hexdigest(),'proof');c=self.cfg|{'active_keys':[self.key,other]}
  bad=self.q.update(self.key,status='blocked',error='unknown result');record_result(self.q,bad,now=1000)
  self.assertEqual(select_job(c,self.q,now=1001)['key'],other)
  self.assertEqual(self.q.get(self.key)['next_at'],1600)
  self.q.update(other,status='complete');self.assertIsNone(select_job(c,self.q,now=1001))

class CycleTests(Tests):
 def test_background_cycle_completes_once_without_a_chat_callback(self):
  from liveclip.material_unattended import cycle
  from tests.test_material_worker import Backend
  b=Backend()
  with patch('liveclip.export_fanout.recover_material_exports',return_value={}):
   result=cycle(self.root,self.q,b)
   self.assertEqual(self.q.get(self.key)['status'],'complete');self.assertEqual(result['status'],'complete')
   calls=list(b.calls);cycle(self.root,Queue(self.q.root),b)
  self.assertEqual(calls,b.calls);self.assertEqual(self.q.get(self.key)['execution_owner'],'unattended_worker')
 def test_user_pause_stops_cycle_before_backend_access(self):
  from liveclip.material_unattended import cycle
  self.put(self.cfg|{'enabled':False,'hold_reason':None})
  with patch('liveclip.export_fanout.recover_material_exports',return_value={}):result=cycle(self.root,self.q,object())
  self.assertEqual(result['status'],'paused');self.assertEqual(self.q.get(self.key)['status'],'pending')
 def test_control_pause_stops_cycle_before_backend_access(self):
  from liveclip.material_unattended import cycle
  (self.root/'outputs').mkdir();(self.root/'outputs/control_state.json').write_text('{"status":"paused_by_user"}')
  with self.assertRaises(RuntimeError):cycle(self.root,self.q,object())

class ReviewRegressionTests(Tests):
 def test_late_rate_error_preserves_user_pause(self):
  from liveclip.production_pipeline import hold_after_api_error
  self.put(self.cfg|{'enabled':False,'hold_reason':'user_pause'})
  hold_after_api_error(self.root,{'status':'blocked','api_error':{'code':40100}})
  self.assertEqual(json.loads((self.root/'config/material_worker.json').read_text())['hold_reason'],'user_pause')
 def test_global_recovery_does_not_use_one_jobs_historical_members(self):
  from liveclip.material_unattended import recover_hold
  self.q.update(self.key,before_ids=['old-broken-alias']);self.put(self.cfg|{'enabled':False,'hold_reason':'requested_batch_reconciliation'})
  class B:
   def readonly_preflight(inner,j):
    if j.get('before_ids'):raise RuntimeError('one old alias unresolved')
    return {'ad_id':PLAN,'request_id':'fresh','ids':[],'opt_status':'ENABLE','status':'LIVE_ROOM_OFF','marketing_goal':'LIVE_PROM_GOODS'}
  self.assertEqual(recover_hold(self.root,self.q,B(),now=1000)['status'],'recovered')
 def test_browser_failure_result_closes_context_for_next_tick(self):
  from liveclip.material_unattended import cycle
  from tests.test_material_worker import Backend
  b=Backend();closed=[]
  class Browser:
   def close(inner):closed.append(True)
  b.browser=Browser()
  TargetClosedError=type('TargetClosedError',(Exception,),{})
  b.preflight=lambda j:(_ for _ in ()).throw(TargetClosedError())
  with patch('liveclip.export_fanout.recover_material_exports',return_value={}):cycle(self.root,self.q,b)
  self.assertEqual(closed,[True])
 def test_bad_source_does_not_stop_other_authorized_queue_work(self):
  import sqlite3
  from liveclip.material_unattended import cycle
  from tests.test_material_worker import Backend
  p=self.root/'data/temporal_pilot/tasks.sqlite3';p.parent.mkdir(parents=True)
  with sqlite3.connect(p) as db:
   db.execute('create table tasks(job text)');db.execute('insert into tasks values (?)',(json.dumps({'processor':'speech_sentence_pause_v2','source_sha256':'bad-source'}),))
  with patch('liveclip.production_pipeline.enrolled',side_effect=ValueError('broken enrollment')):cycle(self.root,self.q,Backend())
  self.assertEqual(self.q.get(self.key)['status'],'complete')
 def test_removed_key_blocks_write_even_after_preflight(self):
  from liveclip.material_backend import Backend
  b=Backend(self.root,None);self.put(self.cfg|{'active_keys':[]})
  with self.assertRaises(RuntimeError):b.writable(self.q.get(self.key))

class ProcessHandoffTests(Tests):
 def test_separate_background_process_waits_then_takes_queue_without_trigger(self):
  import subprocess,sys,time
  script='''import sys
from pathlib import Path
import scripts.material_worker as worker
from tests.test_material_worker import Backend
worker.ROOT=Path(sys.argv[1]);worker.DATA=worker.ROOT/'data/material_worker'
worker.Backend=lambda root,browser:Backend()
worker.run()
'''
  lock=(self.q.root/'worker.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  child=subprocess.Popen([sys.executable,'-c',script,str(self.root)],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  try:
   deadline=time.time()+5
   while not (self.q.root/'service_status.json').exists() and time.time()<deadline:time.sleep(.05)
   self.assertEqual(json.loads((self.q.root/'service_status.json').read_text())['status'],'waiting_for_existing_worker')
   self.assertEqual(self.q.get(self.key)['status'],'pending')
   lock.close() # Kernel unlock is the only trigger. No message or direct tick.
   deadline=time.time()+22
   while self.q.get(self.key)['status']!='complete' and time.time()<deadline:time.sleep(.1)
   self.assertEqual(self.q.get(self.key)['status'],'complete')
   self.assertEqual(self.q.get(self.key)['execution_pid'],child.pid)
  finally:
   lock.close();child.terminate()
   try:child.communicate(timeout=20)
   except subprocess.TimeoutExpired:child.kill();child.communicate()

class FutureAdmissionTests(Tests):
 def test_new_verified_candidate_is_queued_during_machine_hold_and_selected_later(self):
  from liveclip.material_worker import enqueue_candidate_export
  from liveclip.material_unattended import select_job
  source='a'*64;media=self.root/'new.mp4';media.write_bytes(b'new verified media');sha=hashlib.sha256(media.read_bytes()).hexdigest()
  job={'id':'new-job','source_sha256':source,'output':str(self.root/'new-job'),'root':str(self.root)};clip={'id':0,'path':str(media),'sha256':sha}
  out=Path(job['output'])/'product_v1';(out/'candidate_publication/00').mkdir(parents=True)
  (out/'export_00.json').write_text(json.dumps(clip));(out/'candidate_publication/00/delivery_manifest.json').write_text(json.dumps({'clips':[clip]}))
  self.put(self.cfg|{'enabled':False,'hold_reason':'requested_batch_reconciliation','active_keys':[],'authorized_source_sha256':[]})
  with patch('liveclip.export_delivery.validate_publication',return_value=(job,clip)),patch('liveclip.production_pipeline.enrolled',return_value=True):
   result=enqueue_candidate_export(self.root,job,clip)
  self.assertTrue(result['admitted']);cfg=json.loads((self.root/'config/material_worker.json').read_text());self.assertFalse(cfg['enabled'])
  self.assertEqual(cfg['authorized_source_sha256'],[source]);self.assertEqual(select_job(cfg,self.q)['sha256'],sha)

class ParallelTests(Tests):
 def test_two_uploads_overlap_without_parallel_tag_or_append(self):
  import threading
  from liveclip.material_unattended import parallel_uploads
  barrier=threading.Barrier(2);seen=[]
  class Upload:
   def preflight(inner,j):pass
   def lookup(inner,j):
    barrier.wait(timeout=3);seen.append(j['key'])
    return {'id':j['sha256'],'material_id':'123','signature':j['md5'],'request_id':'read'}
  class Coordinator:
   def preflight(inner,j):pass
   def upload_backend(inner):
    b=Upload();b.upload_preflight=b.preflight;return b
  for text in [b'second',b'third']:
   p=self.root/text.decode();p.write_bytes(text);key=self.q.enqueue(p,hashlib.sha256(text).hexdigest(),'proof');self.cfg['active_keys'].append(key)
  self.put(self.cfg|{'upload_concurrency':2})
  results=parallel_uploads(self.root,self.q,Coordinator())
  self.assertEqual(len(results),2);self.assertEqual(len(seen),2)
  self.assertEqual(sum(j['status']=='upload_ready' for j in self.q.all()),2)
  self.assertEqual(sum(j['status']=='pending' for j in self.q.all()),1)
