import hashlib,json,tempfile,unittest
from pathlib import Path
from liveclip.material_worker import enqueue_verified_exports,Queue,ACCOUNT,PLAN
class APIHoldAdmissionTests(unittest.TestCase):
 def test_api_hold_retains_local_verified_exports_without_enabling_worker(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);(root/'config').mkdir();cfg=root/'config/material_worker.json';cfg.write_text(json.dumps({'enabled':False,'account':ACCOUNT,'plan':PLAN,'hold_reason':'platform_40100_readback'}))
   p=root/'verified.mp4';p.write_bytes(b'verified-export-fixture');sha=hashlib.sha256(p.read_bytes()).hexdigest()
   keys=enqueue_verified_exports(root,[{'path':str(p),'sha256':sha}],root/'formal_manifest.json')
   self.assertEqual(len(keys),1);self.assertEqual(Queue(root/'data/material_worker').get(keys[0])['sha256'],sha);self.assertFalse(json.loads(cfg.read_text())['enabled'])
 def test_plain_user_disabled_worker_still_does_not_admit(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);(root/'config').mkdir();(root/'config/material_worker.json').write_text(json.dumps({'enabled':False}))
   self.assertEqual(enqueue_verified_exports(root,[],root/'formal_manifest.json'),[])
 def test_api_hold_with_changed_target_fails_closed(self):
  with tempfile.TemporaryDirectory() as tmp:
   root=Path(tmp);(root/'config').mkdir();(root/'config/material_worker.json').write_text(json.dumps({'enabled':False,'account':'other','plan':PLAN,'hold_reason':'platform_40100_readback'}))
   with self.assertRaises(ValueError):enqueue_verified_exports(root,[],root/'formal_manifest.json')
if __name__=='__main__':unittest.main()
