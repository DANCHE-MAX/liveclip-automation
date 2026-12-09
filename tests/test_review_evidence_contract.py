import unittest
from liveclip.review_evidence_contract import validate
class Tests(unittest.TestCase):
 def review(self):return {'evidence_version':'indexed_evidence_v1','decision':'reject','issues':[{'kind':'promotion','quote':'感谢下单','reason':'下单互动','evidence_ids':['F000']}],'distinct_fact_groups':[]}
 def test_exact_indexed_quote(self):self.assertEqual(validate('感谢下单','感谢下单',{},[{'id':'F000','text':'感谢下单'}],self.review()),[])
 def test_invented_quote_and_wrong_id(self):
  for key,value in [('quote','模型自己说的话'),('evidence_ids',['F999'])]:
   d=self.review();d['issues'][0][key]=value;self.assertTrue(validate('感谢下单','感谢下单',{},[{'id':'F000','text':'感谢下单'}],d))
 def test_fact_count_contradiction(self):
  d=self.review();d['issues'][0]['kind']='insufficient_facts';d['distinct_fact_groups']=[['F000'],['F001']]
  self.assertIn('Fact count contradicts insufficient_facts',validate('感谢下单','感谢下单',{},[{'id':'F000','text':'感谢下单'},{'id':'F001','text':'抗菌'}],d))
 def test_legacy_frozen_verdict_unchanged(self):self.assertEqual(validate('a','b',{},[],{'decision':'uncertain'}),[])

 def test_new_schema_requires_ids_but_frozen_legacy_unchanged(self):
  import tempfile,json
  from pathlib import Path
  from liveclip.review_evidence_contract import contract
  from liveclip.sentence_production import CRITIC
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);schema,prompt=contract(p,'抗菌',{},[{'id':'F000','text':'抗菌'}],CRITIC)
   self.assertIn('evidence_version',schema['required']);self.assertIn('evidence_ids',schema['properties']['issues']['items']['required'])
   self.assertTrue(prompt)
  with tempfile.TemporaryDirectory() as tmp:
   p=Path(tmp);(p/'independent_text_review_v2_input.json').write_text('{}')
   schema,prompt=contract(p,'抗菌',{},[],CRITIC)
   self.assertEqual(schema,CRITIC);self.assertEqual(prompt,'')
