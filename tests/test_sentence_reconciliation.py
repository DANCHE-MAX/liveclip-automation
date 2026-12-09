import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from liveclip.clipping_sop import digest
from liveclip.temporal_pilot.sentence_adapter import execute

class ReconciliationTests(unittest.TestCase):
 def setup_case(self, root):
  work=root/'job/product_v1/sentence_v2';d=work/'candidate_02';d.mkdir(parents=True)
  raw={'id':2,'status':'needs_reconciliation','quality_gate':{'status':'needs_reconciliation','reasons':['Reviewer invented evidence quote']},'source_start':1,'source_end':20,'reference':'原文','actual':'原文'}
  (d/'result.json').write_text(json.dumps(raw));(d/'plan.json').write_text(json.dumps({'product':'上衣'}))
  job={'id':'test-job','root':str(root),'output':str(root/'job'),'source':'unused','source_sha256':'a'*64,'sop_state':'unused'}
  receipt={'action':'exclude','job_id':job['id'],'source_sha256':job['source_sha256'],'candidate_id':2,'result_sha256':digest(d/'result.json'),'reason':'审核引用不可靠，排除此候选，继续其余候选'}
  return work,d,raw,job,receipt
 def invoke(self, job, raw):
  with patch('liveclip.temporal_pilot.sentence_adapter.require_phase_gate'),patch('liveclip.temporal_pilot.sentence_adapter.run',return_value={'results':[raw]}):
   return execute(job,'review')
 def test_scoped_exclusion_continues_without_accepting_or_overwriting_raw(self):
  with tempfile.TemporaryDirectory() as tmp:
   work,d,raw,job,r=self.setup_case(Path(tmp));before=(d/'result.json').read_bytes()
   (d/'reconciliation.json').write_text(json.dumps(r))
   result=self.invoke(job,raw)
   self.assertEqual(result['status'],'waiting_resource')
   final=json.loads((work.parent/'candidate_02/result.json').read_text())
   self.assertEqual(final['status'],'rejected');self.assertEqual((d/'result.json').read_bytes(),before)
   self.assertEqual(self.invoke(job,raw)['status'],'ok')
   self.assertEqual(json.loads((work.parent/'review_result.json').read_text())['accepted'],[])
 def test_model_error_is_quarantined_without_blocking_remaining(self):
  with tempfile.TemporaryDirectory() as tmp:
   work,d,raw,job,r=self.setup_case(Path(tmp))
   self.assertEqual(self.invoke(job,raw)['status'],'waiting_resource')
   final=json.loads((work.parent/'candidate_02/result.json').read_text())
   self.assertTrue(final['quarantined']);self.assertEqual(final['status'],'rejected')
   self.assertEqual(self.invoke(job,raw)['status'],'ok')
   self.assertEqual(json.loads((work.parent/'review_result.json').read_text())['accepted'],[])
 def test_wrong_identity_or_approval_receipt_cannot_bypass_gate(self):
  for key,value in [('result_sha256','bad'),('source_sha256','b'*64),('candidate_id',3),('job_id','other'),('action','accept')]:
   with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
    work,d,raw,job,r=self.setup_case(Path(tmp));r[key]=value
    (d/'reconciliation.json').write_text(json.dumps(r))
    with self.assertRaises(ValueError):self.invoke(job,raw)

 def test_other_candidate_continues_after_quarantine(self):
  with tempfile.TemporaryDirectory() as tmp:
   work,d,raw,job,r=self.setup_case(Path(tmp))
   other={**raw,'id':3,'status':'text_rejected','quality_gate':{'status':'rejected','reasons':['insufficient facts']}}
   d3=work/'candidate_03';d3.mkdir();(d3/'result.json').write_text(json.dumps(other));(d3/'plan.json').write_text(json.dumps({'product':'裤子'}))
   with patch('liveclip.temporal_pilot.sentence_adapter.require_phase_gate'),patch('liveclip.temporal_pilot.sentence_adapter.run',return_value={'results':[raw,other]}):
    for _ in range(3):result=execute(job,'review')
   self.assertEqual(result['status'],'ok')
   final=json.loads((work.parent/'review_result.json').read_text())
   self.assertEqual(len(final['processed']),2);self.assertEqual(final['quarantined'],[2]);self.assertEqual(final['accepted'],[])

 def test_scoped_visual_exclusion_preserves_raw_and_never_accepts(self):
  with tempfile.TemporaryDirectory() as tmp:
   work,d,raw,job,r=self.setup_case(Path(tmp));raw.update(status='visual_review_required',sha256='video-hash')
   (d/'result.json').write_text(json.dumps(raw));(d/'visual_context_review.json').write_text('{}')
   receipt={'action':'exclude','job_id':job['id'],'source_sha256':job['source_sha256'],'candidate_id':raw['id'],'video_sha256':raw['sha256'],'visual_review_sha256':digest(d/'visual_context_review.json'),'reason':'身份未知，隔离','quarantined':True}
   (d/'visual_resolution.json').write_text(json.dumps(receipt));before=(d/'result.json').read_bytes()
   with patch('liveclip.temporal_pilot.sentence_adapter.review_visual',side_effect=AssertionError('no new paid call')):
    self.assertEqual(self.invoke(job,raw)['status'],'waiting_resource')
   final=json.loads((work.parent/'candidate_02/result.json').read_text());self.assertEqual(final['status'],'rejected');self.assertTrue(final['quarantined']);self.assertEqual((d/'result.json').read_bytes(),before)
