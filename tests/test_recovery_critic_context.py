import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from liveclip.sentence_production import review_quality
class CriticContextTests(unittest.TestCase):
 def test_new_critic_does_not_confuse_prior_audit_with_current_audit(self):
  with tempfile.TemporaryDirectory() as tmp:
   with patch('liveclip.sentence_production.seed_text',return_value={'decision':'reject','issues':[],'distinct_fact_groups':[]}) as call:
    review_quality('原文','原文',{'decision':'reject'},[],[],Path(tmp),lambda:None,correction={'attempt':2,'previous_audit':{'reason':'OLD_AUDIT_SENTINEL'},'previous_gate':{'status':'needs_reconciliation'}})
    prompt=call.call_args.args[2]
    self.assertNotIn('OLD_AUDIT_SENTINEL',prompt)
    self.assertIn('只评估本轮first_review',prompt)
 def test_new_node_restart_keeps_same_prompt(self):
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp)
   with patch('liveclip.sentence_production.seed_text',return_value={'decision':'reject','issues':[],'distinct_fact_groups':[]}) as call:
    args=('原文','原文',{'decision':'reject'},[],[],d,lambda:None)
    review_quality(*args,correction={'attempt':1});first=call.call_args.args[2]
    (d/'independent_text_review_v2_input.json').write_text('{}')
    review_quality(*args,correction={'attempt':1});self.assertEqual(call.call_args.args[2],first)
 def test_existing_paid_node_keeps_legacy_prompt(self):
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp);(d/'independent_text_review_v2_input.json').write_text('{}')
   with patch('liveclip.sentence_production.seed_text',return_value={'decision':'reject','issues':[],'distinct_fact_groups':[]}) as call:
    review_quality('原文','原文',{'decision':'reject'},[],[],d,lambda:None,correction={'attempt':2,'previous_audit':{'reason':'OLD_AUDIT_SENTINEL'}})
    self.assertIn('OLD_AUDIT_SENTINEL',call.call_args.args[2]);self.assertFalse((d/'critic_context_policy.json').exists())
