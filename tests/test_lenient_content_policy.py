import unittest,tempfile,json
from pathlib import Path
class Tests(unittest.TestCase):
 def evidence(self):return {'facts':[{'category':'antistatic','evidence_ids':['F000'],'quote':'抗静电面料'}],'issues':[{'kind':'promotion','evidence_ids':['F001'],'quote':'感谢下单','reason':'下单互动','missing_part':''}],'comparison':{'relation':'equivalent','reference_quote':'','actual_quote':'','reason':'一致'}}
 def test_one_fact_and_soft_promotion_not_rejected(self):
  from liveclip.candidate_policy import derive,LENIENT
  s='抗静电面料，感谢下单。';d=derive(s,s,self.evidence(),policy=LENIENT)
  self.assertEqual(d['gate']['status'],'accepted');self.assertTrue(d['audit']['soft_warnings'])
 def test_old_policy_stays_strict(self):
  from liveclip.candidate_policy import derive,VERSION
  s='抗静电面料，感谢下单。';self.assertEqual(derive(s,s,self.evidence(),policy=VERSION)['gate']['status'],'rejected')
 def test_frozen_old_marker_keeps_version(self):
  from liveclip.candidate_policy import bind,VERSION
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);(p/'audit_candidate_policy.json').write_text(json.dumps({'version':VERSION}))
   self.assertEqual(bind(p,'audit',[]),VERSION)
 def test_lenient_gate_does_not_reapply_legacy_soft_bans(self):
  from liveclip.candidate_policy import derive,LENIENT
  from liveclip.sentence_production import quality_decision
  from liveclip.sentence_pause import fact_units
  s='抗静电面料，感谢下单。';d=derive(s,s,self.evidence(),policy=LENIENT)
  self.assertEqual(quality_decision(s,s,d['audit'],fact_units(s),d['critic'])['status'],'accepted')
 def test_real_asr_change_remains_pending(self):
  from liveclip.candidate_policy import derive,LENIENT
  e=self.evidence();e['comparison']={'relation':'material_change','reference_quote':'抗静电面料','actual_quote':'不抗静电面料','reason':'否定改变'}
  e['facts'][0]['quote']='不抗静电面料';a='抗静电面料，感谢下单。';b='不抗静电面料，感谢下单。'
  self.assertEqual(derive(a,b,e,policy=LENIENT)['gate']['status'],'needs_reconciliation')
 def test_lenient_position_receipt_replay(self):
  from tests.test_source_quote_positions import SourcePositionTests
  from liveclip.evidence_text_review import run
  from liveclip.sentence_production import verify_call
  from liveclip.candidate_policy import LENIENT
  fixture=SourcePositionTests();s='抗静电面料，感谢下单。'
  fixture.raw=lambda:{'facts':[{'category':'antistatic','spans':[fixture.span('F000')]}],'issues':[{'kind':'promotion','spans':[fixture.span('F001')],'reason':'下单互动','missing_part':''}],'comparison':{'relation':'equivalent','reference_span':None,'actual_span':None,'reason':'一致'}}
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);(p/'audit_candidate_policy.json').write_text(json.dumps({'version':LENIENT}))
   result=run(p,s,s,'audit',lambda:None,fixture.seed)
   self.assertEqual(result['decision'],'pass');self.assertEqual(verify_call(p,'audit_enums'),result)
 def test_human_rejection_blocks_only_explicit_hash(self):
  from liveclip.human_content_veto import check
  config={'version':'human_content_v1','rejected_video_sha256':['a'*64]}
  with self.assertRaisesRegex(ValueError,'Human rejected'):check('a'*64,config)
  check('b'*64,config)
