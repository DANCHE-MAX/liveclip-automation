import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from liveclip.material_worker import ACCOUNT,PLAN,Queue
from liveclip.temporal_pilot.contracts import identity,MODEL

class CandidateMaterialTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();self.source='a'*64
  self.cfg={'enabled':True,'account':ACCOUNT,'plan':PLAN,'active_keys':['old-approved'],'authorized_source_sha256':[self.source],'isolated_keys':[],'activated_at':0}
  self.config=self.root/'config/material_worker.json';self.config.parent.mkdir();self.config.write_text(json.dumps(self.cfg))
  self.file=self.root/'clip.mp4';self.file.write_bytes(b'approved');self.sha=hashlib.sha256(b'approved').hexdigest()
  jid=identity(self.source,MODEL);self.out=self.root/'data/temporal_pilot/jobs'/jid/'product_v1';self.out.mkdir(parents=True)
  self.job={'id':jid,'root':str(self.root),'output':str(self.out.parent),'source_sha256':self.source}
  self.clip={'id':0,'sha256':self.sha,'path':str(self.file)}
  self.evidence=self.out/'candidate_publication/00/delivery_manifest.json';self.evidence.parent.mkdir(parents=True);self.evidence.write_text(json.dumps({'source_sha256':self.source,'candidate_id':0,'clips':[self.clip]}));(self.out/'export_00.json').write_text(json.dumps(self.clip))
 def call(self):
  from liveclip.material_worker import enqueue_candidate_export
  with patch('liveclip.export_delivery.validate_publication',return_value=(self.job,self.clip)):
   return enqueue_candidate_export(self.root,self.job,self.clip)
 def test_verified_candidate_is_admitted_without_final_source_manifest(self):
  result=self.call();cfg=json.loads(self.config.read_text());key=ACCOUNT+':'+PLAN+':'+self.sha
  self.assertTrue(result['admitted']);self.assertEqual(cfg['active_keys'],['old-approved',key]);self.assertFalse((self.out/'delivery_manifest.json').exists())
  row=Queue(self.root/'data/material_worker').get(key);self.assertEqual(row['evidence'],str(self.evidence));self.assertEqual(row['status'],'pending')
 def test_duplicate_completed_or_unknown_task_is_not_reset(self):
  self.call();q=Queue(self.root/'data/material_worker');key=ACCOUNT+':'+PLAN+':'+self.sha;q.update(key,status='blocked',upload_intent=123)
  self.call();self.assertEqual(len(q.all()),1);self.assertEqual(q.get(key)['upload_intent'],123);self.assertEqual(q.get(key)['status'],'blocked')
 def test_unapproved_or_isolated_source_cannot_expand_whitelist(self):
  for cfg in [self.cfg|{'authorized_source_sha256':['b'*64]},self.cfg|{'isolated_keys':[ACCOUNT+':'+PLAN+':'+self.sha]}]:
   self.config.write_text(json.dumps(cfg))
   with self.assertRaises(ValueError):self.call()
   self.assertEqual(json.loads(self.config.read_text())['active_keys'],['old-approved'])
 def test_invalid_candidate_proof_never_enqueues(self):
  from liveclip.material_worker import enqueue_candidate_export
  with patch('liveclip.export_delivery.validate_publication',side_effect=ValueError('SOP9 not complete')):
   with self.assertRaises(ValueError):enqueue_candidate_export(self.root,self.job,self.clip)
  self.assertFalse((self.root/'data/material_worker/queue.sqlite3').exists())
 def test_pause_between_enqueue_and_admission_preserves_safety(self):
  original=Queue.enqueue
  def pause(q,*args):
   key=original(q,*args);self.config.write_text(json.dumps(self.cfg|{'enabled':False}));return key
  with patch.object(Queue,'enqueue',pause):result=self.call()
  self.assertFalse(result['admitted']);self.assertEqual(json.loads(self.config.read_text())['active_keys'],['old-approved'])

class DispatchTests(unittest.TestCase):
 def test_zip_failure_cannot_prevent_material_registration(self):
  from liveclip.export_fanout import dispatch
  with tempfile.TemporaryDirectory() as tmp:
   job={'root':tmp,'output':tmp,'source_sha256':'a'*64};clip={'id':0,'sha256':'b'*64}
   with patch('liveclip.export_fanout.enqueue_zip',side_effect=ValueError('ZIP blocked')),patch('liveclip.export_fanout.enqueue_material',return_value={'status':'queued','keys':['key'],'admitted':True}) as material,patch('liveclip.export_fanout.wake_material'):
    result=dispatch(job,clip)
   material.assert_called_once();self.assertEqual(result['zip']['status'],'error');self.assertTrue(result['material']['admitted'])
 def test_material_failure_cannot_prevent_zip_registration(self):
  from liveclip.export_fanout import dispatch
  with tempfile.TemporaryDirectory() as tmp:
   job={'root':tmp,'output':tmp,'source_sha256':'a'*64};clip={'id':0,'sha256':'b'*64}
   with patch('liveclip.export_fanout.enqueue_zip',return_value={'status':'ready'}) as zip_,patch('liveclip.export_fanout.enqueue_material',side_effect=ValueError('material not authorized')),patch('liveclip.export_fanout.wake_zip') as wake:
    result=dispatch(job,clip)
   zip_.assert_called_once();self.assertFalse(zip_.call_args.kwargs['notify']);wake.assert_called_once();self.assertEqual(result['zip']['status'],'ready');self.assertEqual(result['material']['status'],'error')
 def test_both_ledgers_are_registered_before_either_consumer_is_woken(self):
  from liveclip.export_fanout import dispatch
  events=[]
  with tempfile.TemporaryDirectory() as tmp:
   job={'root':tmp,'output':tmp,'source_sha256':'a'*64};clip={'id':0,'sha256':'b'*64}
   with patch('liveclip.export_fanout.enqueue_zip',side_effect=lambda *a,**k:events.append('zip_queue') or {'status':'ready'}),patch('liveclip.export_fanout.enqueue_material',side_effect=lambda *a,**k:events.append('material_queue') or {'status':'queued','admitted':True}),patch('liveclip.export_fanout.wake_zip',side_effect=lambda *a:events.append('zip_wake')),patch('liveclip.export_fanout.wake_material',side_effect=lambda *a:events.append('material_wake')):
    dispatch(job,clip)
  self.assertEqual(events[:2],['zip_queue','material_queue']);self.assertEqual(set(events[2:]),{'zip_wake','material_wake'})

class CompletedSpoolTests(CandidateMaterialTests):
 def test_completed_cleaned_spool_is_not_recreated_or_requeued(self):
  self.call();q=Queue(self.root/'data/material_worker');key=ACCOUNT+':'+PLAN+':'+self.sha;row=q.get(key);q.update(key,status='complete',video_id='existing')
  spool=Path(row['path']);spool.unlink();again=self.call()
  self.assertEqual(again['status'],'complete');self.assertFalse(spool.exists());self.assertEqual(q.get(key)['video_id'],'existing')

class ConsumerAdmissionTests(unittest.TestCase):
 def test_isolation_wins_even_when_key_is_in_active_list(self):
  from liveclip.material_worker import job_admitted
  cfg={'active_keys':['key'],'isolated_keys':['key']}
  self.assertFalse(job_admitted(cfg,{'key':'key'}));self.assertTrue(job_admitted(cfg|{'isolated_keys':[]},{'key':'key'}))
