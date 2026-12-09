import unittest,tempfile,json
from pathlib import Path
from liveclip.batch_delivery import finish_text,require_finished,batch_mode
class BatchTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
 def test_completion_wording(self):
  self.assertIn('【批次 CP-1】整批视频已完成剪辑。',finish_text('CP-1',[{'exported':2,'initial':3,'rejected':1}]))
 def test_unfinished_cannot_deliver(self):
  with self.assertRaises(ValueError):require_finished(self.root,{'id':'CP-1','finished':False})
 def test_finished_requires_exact_readback(self):
  with self.assertRaises(ValueError):require_finished(self.root,{'id':'CP-1','finished':True,'finish_text':'done','messages':['om_x']})
 def test_mode_opt_in(self):
  self.assertFalse(batch_mode(self.root))
  (self.root/'config').mkdir();(self.root/'config/clip_progress.json').write_text(json.dumps({'enabled':True,'deliver_after_batch':True}))
  self.assertTrue(batch_mode(self.root))
 def test_verified_finish_allows_delivery(self):
  import hashlib
  (self.root/'config').mkdir();(self.root/'config/clip_progress.json').write_text(json.dumps({'chat_id':'chat','app_id':'bot'}))
  k=hashlib.sha256(b'CP-1-finish').hexdigest()[:40];p=self.root/'data/clip_progress/messages'/k;p.mkdir(parents=True)
  (p/'verified.json').write_text(json.dumps({'text':'done','message_id':'om_1','message_exists':True,'chat_id':'chat','sender_id':'bot'}));(p/'intent.json').write_text(json.dumps({'text':'done'}))
  b={'id':'CP-1','finished':True,'finish_text':'done','messages':['om_1']}
  self.assertEqual(require_finished(self.root,b)['message_id'],'om_1')
  with self.assertRaises(ValueError):require_finished(self.root,b|{'finish_text':'changed'})
 def test_empty_batch_no_zip_wording(self):
  self.assertIn('不发送空ZIP',finish_text('CP-1',[{'exported':0,'initial':2,'rejected':2}]))
