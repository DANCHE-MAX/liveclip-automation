import hashlib,json,tempfile,unittest
from pathlib import Path
from liveclip.material_worker import enqueue_verified_exports,ACCOUNT,PLAN,config,Queue
from liveclip.temporal_pilot.contracts import identity,MODEL
class SourceAdmissionTests(unittest.TestCase):
 def root(self,tmp,allowed):
  r=Path(tmp).resolve();(r/'config').mkdir();(r/'config/material_worker.json').write_text(json.dumps({'enabled':True,'account':ACCOUNT,'plan':PLAN,'active_keys':['old-approved'],'authorized_source_sha256':allowed}));return r
 def export(self,r,source):
  p=r/'clip.mp4';p.write_bytes(b'clip');sha=hashlib.sha256(p.read_bytes()).hexdigest();e=r/'data/temporal_pilot/jobs'/identity(source,MODEL)/'product_v1/delivery_manifest.json';e.parent.mkdir(parents=True);e.write_text(json.dumps({'source_sha256':source,'clips':[{'sha256':sha}]}));return {'path':str(p),'sha256':sha},e
 def test_exact_authorized_source_automatically_admits_key_preserving_old_keys(self):
  with tempfile.TemporaryDirectory() as tmp:
   r=self.root(tmp,['a'*64]);c,e=self.export(r,'a'*64);keys=enqueue_verified_exports(r,[c],e);cfg=json.loads((r/'config/material_worker.json').read_text())
   self.assertEqual(cfg['active_keys'],['old-approved',keys[0]]);self.assertTrue(list((r/'data/material_worker/source_admissions').glob('*.json')))
 def test_unlisted_source_keeps_original_active_keys(self):
  with tempfile.TemporaryDirectory() as tmp:
   r=self.root(tmp,['b'*64]);c,e=self.export(r,'a'*64);enqueue_verified_exports(r,[c],e);self.assertEqual(json.loads((r/'config/material_worker.json').read_text())['active_keys'],['old-approved'])
 def test_different_clip_or_noncanonical_manifest_cannot_expand_admission(self):
  with tempfile.TemporaryDirectory() as tmp:
   r=self.root(tmp,['a'*64]);c,e=self.export(r,'a'*64);v=json.loads(e.read_text());v['clips']=[{'sha256':'b'*64}];e.write_text(json.dumps(v))
   with self.assertRaises(ValueError):enqueue_verified_exports(r,[c],e)
   self.assertEqual(json.loads((r/'config/material_worker.json').read_text())['active_keys'],['old-approved'])
 def test_source_guard_without_explicit_key_list_fails_closed(self):
  for value in (None,'missing'):
   with tempfile.TemporaryDirectory() as tmp:
    r=self.root(tmp,['a'*64]);p=r/'config/material_worker.json';v=json.loads(p.read_text())
    if value=='missing':v.pop('active_keys')
    else:v['active_keys']=value
    p.write_text(json.dumps(v))
    with self.assertRaises(ValueError):config(r)
 def test_pause_between_enqueue_and_admission_keeps_key_unadmitted(self):
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as tmp:
   r=self.root(tmp,['a'*64]);c,e=self.export(r,'a'*64);original=Queue.enqueue
   def pause(queue,*args):
    key=original(queue,*args);p=r/'config/material_worker.json';v=json.loads(p.read_text());v['enabled']=False;p.write_text(json.dumps(v));return key
   with patch.object(Queue,'enqueue',pause):enqueue_verified_exports(r,[c],e)
   self.assertEqual(json.loads((r/'config/material_worker.json').read_text())['active_keys'],['old-approved'])
if __name__=='__main__':unittest.main()
