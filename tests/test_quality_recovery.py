import unittest,tempfile,json,importlib.util
from pathlib import Path
from unittest.mock import patch
class QualityRecoveryTests(unittest.TestCase):
 def api(self):
  self.assertIsNotNone(importlib.util.find_spec('liveclip.quality_recovery'),'Missing bounded quality recovery')
  from liveclip import quality_recovery
  return quality_recovery
 def test_overlap_keeps_first_legal_windows_unchanged(self):
  m=self.api();opts=[{'id':'a','start':0,'end':20},{'id':'b','start':10,'end':30},{'id':'c','start':30,'end':50}]
  choices=[{'window_id':x,'reason':'r'} for x in ['a','b','a','c']]
  kept,dropped=m.disjoint_choices(opts,choices)
  self.assertEqual(kept,[choices[0],choices[3]]);self.assertEqual([x['index'] for x in dropped],[1,2]);self.assertEqual(opts[0]['end'],20)
 def test_unknown_windows_not_silently_discarded(self):
  m=self.api()
  with self.assertRaises(ValueError):m.disjoint_choices([], [{'window_id':'unknown'}])
 def test_review_reuses_media_preserves_original_and_bounds_calls(self):
  m=self.api()
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp)/'candidate_00';d.mkdir();raw={'status':'needs_reconciliation','reference':'原文','actual':'原文','quality_gate':{'status':'needs_reconciliation','reasons':['conflict']},'audit':{'decision':'pass'},'video':'same.mp4','sha256':'same'}
   (d/'result.json').write_text(json.dumps(raw));(d.parent/'sentence_timeline.json').write_text(json.dumps({'sentences':[]}));before=(d/'result.json').read_bytes()
   with patch.object(m,'verify_original'),patch.object(m,'verify_attempt',side_effect=lambda r,*a:r),patch('liveclip.sentence_pause.review_text_enums',return_value=({'decision':'reject'},[],[])) as first,patch('liveclip.sentence_production.review_quality',return_value={'status':'needs_reconciliation','reasons':['conflict']}):
    for _ in range(3):self.assertEqual(m.recover_review(raw,d,lambda:None)['status'],'needs_reconciliation')
    self.assertEqual(first.call_count,2)
   self.assertEqual((d/'result.json').read_bytes(),before)
 def test_completed_candidate_never_reviewed_again(self):
  m=self.api();raw={'status':'visual_review_required'}
  with patch.object(m,'verify_original') as v:self.assertEqual(m.recover_review(raw,Path('/unused'),lambda:None),raw);v.assert_not_called()
 def test_repaired_verdict_is_recomputed_and_tampering_rejected(self):
  m=self.api()
  from liveclip.sentence_pause import fact_units
  from liveclip.sentence_production import quality_decision
  text='面料柔软，里衬透气。';audit=dict(decision='pass',opening='complete',ending='complete',topic='single_product',content='product_only',comparison='equivalent',information_score=4,completeness_score=4,fact_ids=['F000','F001'],reason='完整')
  critic={'decision':'pass','issues':[],'distinct_fact_groups':[['F000'],['F001']]}
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp)/'candidate_00';d.mkdir();raw={'status':'needs_reconciliation','reference':text,'actual':text,'audit':audit,'sha256':'same','quality_gate':{'status':'needs_reconciliation'}}
   (d/'result.json').write_text(json.dumps(raw));(d.parent/'sentence_timeline.json').write_text('{}')
   f=d/'text_recovery/attempt_01';f.mkdir(parents=True);m.freeze(f/'identity.json',{**m.identity(raw,d),'attempt':1})
   value={**raw,'audit':audit,'fact_units':fact_units(text),'facts':2,'quality_gate':quality_decision(text,text,audit,fact_units(text),critic),'status':'visual_review_required','review_recovery':{'attempt':1,'folder':str(f),'original_result_sha256':m.digest(d/'result.json')}}
   with patch('liveclip.sentence_production.verify_call',side_effect=lambda f,label:audit if label=='audit_enums' else critic):
    self.assertEqual(m.verify_attempt(value,raw,d,f,1),value)
    bad={**value,'actual':'篡改原文'}
    with self.assertRaises(ValueError):m.verify_attempt(bad,raw,d,f,1)
    audit['opening']='incomplete'
    with self.assertRaises(ValueError):m.verify_attempt(value,raw,d,f,1)
 def test_repaired_rejection_stops_without_second_attempt(self):
  m=self.api()
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp)/'candidate_00';d.mkdir();raw={'status':'needs_reconciliation','reference':'原文','actual':'原文','quality_gate':{'status':'needs_reconciliation','reasons':['conflict']},'audit':{'decision':'pass'},'sha256':'same'}
   (d/'result.json').write_text(json.dumps(raw));(d.parent/'sentence_timeline.json').write_text(json.dumps({'sentences':[]}))
   with patch.object(m,'verify_original'),patch.object(m,'verify_attempt',side_effect=lambda r,*a:r),patch('liveclip.sentence_pause.review_text_enums',return_value=({'decision':'reject'},[],[])) as first,patch('liveclip.sentence_production.review_quality',return_value={'status':'rejected','reasons':['incomplete']}):
    for _ in range(2):self.assertEqual(m.recover_review(raw,d,lambda:None)['status'],'text_rejected')
    self.assertEqual(first.call_count,1)
