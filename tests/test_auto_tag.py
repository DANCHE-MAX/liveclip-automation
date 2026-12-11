import unittest,tempfile,json
from pathlib import Path
from liveclip.auto_tag import AutoTag, TagBlocked

class AutoTagTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.target={'account':'1795124141125659','video_id':'video','material_id':'123','md5':'a'*32,'sha256':'b'*64}
  self.tags=['旧标签'];self.calls=0
  self.runner=AutoTag(Path(self.tmp.name)/'ledger.json')
 def read(self):return dict(self.target,tags=list(self.tags),request_id='official-get')
 def write(self,target):self.calls+=1;self.tags.append('切片')
 def test_add_readback_and_repeat(self):
  self.assertEqual(self.runner.run(self.target,self.read,self.write)['status'],'confirmed')
  self.runner.run(self.target,self.read,self.write);self.assertEqual(self.calls,1)
  self.assertIn('旧标签',self.tags)
 def test_uncertain_never_resubmitted(self):
  def fail(t):self.calls+=1;raise TimeoutError()
  with self.assertRaises(TagBlocked):self.runner.run(self.target,self.read,fail)
  with self.assertRaises(TagBlocked):self.runner.run(self.target,self.read,self.write)
  self.assertEqual(self.calls,1)
 def test_null_blocks_without_ui_before_evidence(self):
  with self.assertRaises(TagBlocked):self.runner.run(self.target,lambda:dict(self.read(),tags=None),self.write)
  self.assertEqual(self.calls,0)
 def test_identity_change_blocks(self):
  with self.assertRaises(TagBlocked):self.runner.run(self.target,lambda:dict(self.read(),material_id='999'),self.write)
 def test_dropped_old_tags_not_success(self):
  def drop(t):self.tags=['切片']
  with self.assertRaises(TagBlocked):self.runner.run(self.target,self.read,drop)
 def test_success_after_uncertain_readback(self):
  def timeout(t):self.tags.append('切片');raise TimeoutError()
  with self.assertRaises(TagBlocked):self.runner.run(self.target,self.read,timeout)
  self.assertEqual(self.runner.run(self.target,self.read,self.write)['status'],'confirmed')
  self.assertEqual(self.calls,0)
 def test_null_accepts_bound_ui_preflight_but_requires_api_final(self):
  def read():return dict(self.read(),tags=None if '切片' not in self.tags else self.tags)
  def observe(t):return dict(t,tags=['旧标签'],evidence='observed-ui')
  self.assertEqual(self.runner.run(self.target,read,self.write,observe=observe)['status'],'confirmed')
 def test_null_rejects_wrong_ui_target(self):
  def observe(t):return dict(t,material_id='999',tags=[],evidence='observed-ui')
  with self.assertRaises(TagBlocked):self.runner.run(self.target,lambda:dict(self.read(),tags=None),self.write,observe=observe)

class PipelineTests(unittest.TestCase):
 def test_hook_runs_before_plans_and_api_rechecks(self):
  from tests.test_post_upload import PostUploadTests
  from liveclip.post_upload import PostUpload
  fixture=PostUploadTests();fixture.setUp()
  try:
   fixture.a.tags=[];calls=[]
   def tagger(clip,account,found):calls.append(account);fixture.a.tags=['切片']
   r=PostUpload(fixture.state,tagger=tagger,sleep=lambda _:None).process([fixture.clip],fixture.a)
   self.assertEqual(r['status'],'complete');self.assertEqual(len(calls),1)
  finally:fixture.doCleanups()
 def test_hook_cannot_drop_previous_labels(self):
  from tests.test_post_upload import PostUploadTests
  from liveclip.post_upload import PostUpload,Blocked
  fixture=PostUploadTests();fixture.setUp()
  try:
   fixture.a.tags=['旧标签']
   def tagger(*args):fixture.a.tags=['切片']
   with self.assertRaises(Blocked):PostUpload(fixture.state,tagger=tagger,sleep=lambda _:None).process([fixture.clip],fixture.a)
   self.assertEqual(fixture.a.writes,0)
  finally:fixture.doCleanups()

class FactoryTests(unittest.TestCase):
 def test_pipeline_adapter_runs_transaction(self):
  from liveclip.auto_tag import make_tagger
  from tests.test_post_upload import PostUploadTests
  from liveclip.post_upload import PostUpload
  fixture=PostUploadTests();fixture.setUp()
  try:
   fixture.a.tags=[];old_video=fixture.a.video
   fixture.a.video=lambda c,a:dict(old_video(c,a),material_id='123',filename='clip.mp4')
   def add(t):fixture.a.tags=['切片']
   tagger=make_tagger(fixture.root/'tags.json',fixture.a,add)
   self.assertEqual(PostUpload(fixture.state,tagger=tagger,sleep=lambda _:None).process([fixture.clip],fixture.a)['status'],'complete')
  finally:fixture.doCleanups()

class LocalCancellationTests(AutoTagTests):
 def test_control_cancellation_before_ui_write_remains_retryable(self):
  from liveclip.post_upload import WriteNotSent
  def stopped(target):raise WriteNotSent('local pause before click')
  with self.assertRaises(WriteNotSent):self.runner.run(self.target,self.read,stopped)
  self.assertEqual(self.runner.run(self.target,self.read,self.write)['status'],'confirmed')
  self.assertEqual(self.calls,1)
