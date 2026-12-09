import unittest
from liveclip.doubao_product import select_spans,apply_corrections,similarity
class ProductContracts(unittest.TestCase):
 def test_anchors_quote_exact_source(self):
  result=select_spans('甲乙丙丁戊己庚辛壬癸',{'sections':[{'title':'主题','kind':'product','first':'甲乙丙','last':'辛壬癸','reason':'完整'}]})
  self.assertEqual(result[0]['text'],'甲乙丙丁戊己庚辛壬癸')
 def test_overlap_or_rewrite_rejected(self):
  with self.assertRaises(ValueError):select_spans('甲乙丙丁戊己庚辛壬癸',{'sections':[{'title':'主题','kind':'product','first':'不存在','last':'辛壬癸','reason':'完整'}]})
 def test_correction_preserves_original_and_has_evidence(self):
  self.assertEqual(apply_corrections('这个是有道的',[{'before':'有道的','after':'有到的','reason':'原音同音识别错误'}]),'这个是有到的')
  with self.assertRaises(ValueError):apply_corrections('一句话',[{'before':'一句话','after':'','reason':'删掉提高分数'}])
 def test_large_rewrite_refused(self):
  with self.assertRaises(ValueError):apply_corrections('甲乙丙丁戊己庚辛壬癸',[{'before':'甲乙丙丁戊己庚辛壬癸','after':'你好','reason':'润色'}])
 def test_similarity_penalizes_missing_and_extra(self):
  self.assertEqual(similarity('甲乙丙丁','甲乙'),.5);self.assertEqual(similarity('你好，S码','你好s码'),1)

class ProductBoundaryTests(unittest.TestCase):
 def test_model_times_must_be_finite_inside_window_and_under_60(self):
  from liveclip.product_review import validate_bounds
  validate_bounds(1,61,80)
  for a,b,d in [(0,61,80),(-1,2,80),(0,81,80),(0,float('nan'),80),(False,4,80)]:
   with self.assertRaises(ValueError):validate_bounds(a,b,d)
 def test_incomplete_full_coverage_rejected(self):
  with self.assertRaises(ValueError):select_spans('甲乙丙丁戊己庚辛壬癸',{'sections':[{'title':'主题','kind':'product','first':'乙丙丁','last':'辛壬癸','reason':'漏开头'}]})
 def test_duplicate_reference_correction_refused(self):
  with self.assertRaises(ValueError):apply_corrections('有道的有道的',[{'before':'有道的','after':'有到的','reason':'无法唯一定位'}])

class IndexedSelectionTests(unittest.TestCase):
 def test_positions_recover_original_without_model_rewrite(self):
  from liveclip.doubao_product import indexed_spans
  rows=indexed_spans('甲乙丙丁戊己',{'sections':[{'start':0,'end':3,'kind':'product','title':'a','reason':'完整'},{'start':3,'end':6,'kind':'other','title':'b','reason':'其他'}]})
  self.assertEqual([r['text'] for r in rows],['甲乙丙','丁戊己'])
 def test_gaps_or_overlap_refused(self):
  from liveclip.doubao_product import indexed_spans
  for start in [2,4]:
   with self.assertRaises(ValueError):indexed_spans('甲乙丙丁戊己',{'sections':[{'start':0,'end':3,'kind':'product','title':'a','reason':'完整'},{'start':start,'end':6,'kind':'other','title':'b','reason':'其他'}]})

class FrozenReceiptTests(unittest.TestCase):
 def test_shared_cache_cannot_replace_prior_decision(self):
  from pathlib import Path
  import tempfile,json,hashlib
  from unittest.mock import patch
  from liveclip.doubao_product import call,obj,text
  with tempfile.TemporaryDirectory() as tmp:
   out=Path(tmp)/'product_v1/candidate_01/attempt_0';schema=obj({'text':text()});original={'text':'原先输出'}
   with patch('liveclip.doubao_product.review_cached',return_value=original):call(out,'audit','prompt',None,schema,'system',lambda:None)
   inp=json.loads((out/'audit_input.json').read_text());local=out/'model_cache';local.mkdir()
   receipt={'status':'complete','decision':original,'model':inp['model'],'audio_sha256':None,'image_sha256':[],'prompt_sha256':hashlib.sha256(b'prompt').hexdigest(),'system_prompt_sha256':hashlib.sha256(b'system').hexdigest()}
   (local/'same.json').write_text(json.dumps(receipt));shared=Path(tmp)/'product_v1/model_cache';(shared/'same.json').write_text(json.dumps({**receipt,'decision':{'text':'另一次输出'}}))
   with patch('liveclip.doubao_product.review_cached') as client:
    self.assertEqual(call(out,'audit','prompt',None,schema,'system',lambda:None),original);client.assert_not_called()

class ProductHoldTests(unittest.TestCase):
 def test_job_hold_blocks_all_processing_without_model_call(self):
  import tempfile,json
  from pathlib import Path
  from unittest.mock import patch
  from liveclip.temporal_pilot.product_adapter import execute
  with tempfile.TemporaryDirectory() as tmp:
   base=Path(tmp)/'job';out=base/'product_v1';out.mkdir(parents=True)
   (out/'production_hold.json').write_text(json.dumps({'reason':'Pilot failed boundary acceptance'}))
   with patch('liveclip.temporal_pilot.product_adapter.review_candidate') as model:
    for step in ['semantic','verify_semantic','review','verify_review','export','register']:
     r=execute({'root':tmp,'output':str(base)},step)
     self.assertEqual(r['status'],'needs_reconciliation')
    model.assert_not_called()
