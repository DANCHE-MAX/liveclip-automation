import unittest,tempfile,json
from pathlib import Path
from liveclip.material_notice import tick
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.spec={'batch_id':'ZT-20261208-001','keys':['a','b'],'account':'1795124141125659'};self.rows={k:{'account':self.spec['account'],'status':'tag_complete','sha256':k,'video_id':'v'+k,'material_id':'1','tag_readback':{'status':'confirmed','readback':{'sha256':k,'video_id':'v'+k,'material_id':'1','account':self.spec['account'],'tags':['切片'],'request_id':'r'}}} for k in self.spec['keys']};self.calls=[]
 def tearDown(self):self.tmp.cleanup()
 def send(self,key,text):self.calls.append((key,text));return 'om_test'
 def test_waits_for_every_item(self):
  self.rows['b']['status']='pending';r=tick(self.root,self.spec,self.rows.get,self.send);self.assertEqual(r['status'],'waiting');self.assertFalse(self.calls)
 def test_sends_once_after_verified(self):
  self.assertEqual(tick(self.root,self.spec,self.rows.get,self.send)['status'],'sent_verified');tick(self.root,self.spec,self.rows.get,self.send);self.assertEqual(len(self.calls),1);self.assertIn('共2条，有2条完成打标',self.calls[0][1]);self.assertIn('未执行新的计划追加',self.calls[0][1])
 def test_missing_tag_proof_blocks(self):
  self.rows['b']['tag_readback']['readback']['tags']=[]
  with self.assertRaises(ValueError):tick(self.root,self.spec,self.rows.get,self.send)
  self.assertFalse(self.calls)
 def test_unknown_job_not_zero(self):
  self.rows.pop('b');self.assertEqual(tick(self.root,self.spec,self.rows.get,self.send)['status'],'waiting');self.assertFalse(self.calls)
if __name__=='__main__':unittest.main()
