import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
from liveclip.policy_recheck import recheck,effective
class Tests(unittest.TestCase):
 def raw(self):return {'status':'needs_reconciliation','reference':'这个是蓝色，面料柔软。','actual':'这个是蓝色，面料柔软。','sha256':'abc','source_sha256':'src','audit':{'decision':'reject'},'quality_gate':{'status':'needs_reconciliation'}}
 def test_verifier_recomputes_outcome_and_rejects_tampering(self):
  from liveclip.policy_recheck import identity,reconstruct,verify_attempt,VERSION
  from liveclip.sentence_pause import fact_units
  from liveclip.sentence_production import quality_decision
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp)/'candidate_00';d.mkdir();raw=self.raw();(d/'result.json').write_text(json.dumps(raw));(d.parent/'sentence_timeline.json').write_text('{}')
   f=d/'policy_review_v1/attempt_01';f.mkdir(parents=True);(f/'identity.json').write_text(json.dumps(identity(raw,d,1)))
   for label in ('audit_enums','independent_text_review_v2'):
    (f/(label+'_clip_contract.json')).write_text(json.dumps({'version':VERSION}))
    (f/(label+'_clip_identity.json')).write_text(json.dumps({'reference':raw['reference'],'actual':raw['actual'],'outside_context':[],'excluded_from_model':True}))
   audit={'decision':'pass','opening':'complete','ending':'complete','topic':'single_product','content':'product_only','comparison':'equivalent','information_score':4,'completeness_score':4,'fact_ids':['F000','F001'],'reason':'本片完整'};critic={'decision':'pass','issues':[],'distinct_fact_groups':[['F000'],['F001']]};units=fact_units(raw['actual']);gate=quality_decision(raw['reference'],raw['actual'],audit,units,critic);value=reconstruct(raw,d,1,audit,units,gate)
   with patch('liveclip.sentence_production.verify_call',side_effect=lambda folder,label:audit if label=='audit_enums' else critic):
    self.assertEqual(verify_attempt(value,raw,d,1),value)
    with self.assertRaises(ValueError):verify_attempt({**value,'actual':'篡改台词'},raw,d,1)
    audit['comparison']='material_change'
    with self.assertRaises(ValueError):verify_attempt(value,raw,d,1)
 def test_same_media_and_two_attempt_budget_restart(self):
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp)/'candidate_00';d.mkdir();(d/'text_review').mkdir();(d/'text_review/audit_enums_input.json').write_text('{}');raw=self.raw();(d/'result.json').write_text(json.dumps(raw));(d.parent/'sentence_timeline.json').write_text(json.dumps({'sentences':[]}))
   with patch('liveclip.policy_recheck.verify_original'),patch('liveclip.policy_recheck.verify_attempt',side_effect=lambda v,*args:v),patch('liveclip.sentence_pause.review_text_enums',return_value=({'decision':'pass','fact_ids':['F000','F001']},[],[])) as audit,patch('liveclip.sentence_production.review_quality',return_value={'status':'needs_reconciliation','reasons':['disagree']}):
    for _ in range(3):value=recheck(raw,d,lambda:None)
    self.assertEqual(audit.call_count,2);self.assertEqual(value['sha256'],raw['sha256']);self.assertEqual(json.loads((d/'result.json').read_text()),raw)
 def test_completed_or_new_contract_node_not_replayed(self):
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp);raw={'status':'visual_review_required'}
   with patch('liveclip.policy_recheck.verify_original') as verify:self.assertEqual(recheck(raw,d,lambda:None),raw);verify.assert_not_called()
 def test_new_contract_does_not_get_extra_budget(self):
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp);(d/'text_review').mkdir();(d/'text_review/audit_enums_clip_contract.json').write_text('{}');raw=self.raw()
   with patch('liveclip.policy_recheck.verify_original') as v:self.assertEqual(recheck(raw,d,lambda:None),raw);v.assert_not_called()
if __name__=='__main__':unittest.main()
