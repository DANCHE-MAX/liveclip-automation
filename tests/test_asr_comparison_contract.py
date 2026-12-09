import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
from liveclip.sentence_pause import review_text_enums
class ComparisonContractTests(unittest.TestCase):
 def test_new_audit_defines_comparison_as_transcription_equivalence(self):
  with tempfile.TemporaryDirectory() as tmp,patch('liveclip.sentence_pause.seed_text',return_value={}) as call:
   review_text_enums('面料柔软。',{'text':'面料柔软。'},[],Path(tmp),lambda:None)
   self.assertIn('comparison只表示reference与actual两次转写',call.call_args.args[2])
 def test_existing_paid_prompt_is_preserved_and_new_prompt_stays_stable(self):
  from liveclip.sentence_pause import asr_comparison_contract
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp);(d/'old_input.json').write_text('{}')
   self.assertEqual(asr_comparison_contract('frozen',d,'old'),'frozen')
   first=asr_comparison_contract('new',d,'new');(d/'new_input.json').write_text('{}')
   self.assertEqual(asr_comparison_contract('new',d,'new'),first)
 def test_semantic_change_gate_is_not_relaxed(self):
  from liveclip.sentence_pause import enum_pass,fact_units
  t='面料柔软，里衬透气。';a=dict(decision='pass',opening='complete',ending='complete',topic='single_product',content='product_only',comparison='material_change',information_score=5,completeness_score=5,fact_ids=['F000','F001'])
  self.assertFalse(enum_pass(t,t,a,fact_units(t)))
