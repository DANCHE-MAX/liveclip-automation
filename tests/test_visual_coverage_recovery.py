import unittest,importlib.util,tempfile,json
from pathlib import Path
from unittest.mock import patch
class CoverageTests(unittest.TestCase):
 def api(self):
  self.assertIsNotNone(importlib.util.find_spec('liveclip.visual_coverage_recovery'))
  from liveclip import visual_coverage_recovery
  return visual_coverage_recovery
 def row(self,i):return dict(id=i,product_visible=True,matches_product=True,empty=False,uncertain=False,reason='商品可见')
 def test_only_missing_frame_is_merged_no_existing_verdict_changed(self):
  m=self.api();first=[self.row(0)];extra=[self.row(1)];self.assertEqual(m.merge([0,1],first,extra),first+extra)
 def test_duplicate_unknown_and_bad_boolean_are_not_silently_fixed(self):
  m=self.api()
  for extra in [[self.row(0)],[self.row(3)],[{**self.row(1),'uncertain':'false'}]]:
   with self.assertRaises(ValueError):m.merge([0,1],[self.row(0)],extra)
 def test_repairs_only_missing_image_once_and_reuses_receipt(self):
  m=self.api()
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp);rows=[]
   for i in range(2):
    p=d/f'{i}.jpg';p.write_bytes(bytes([i]));rows.append({'id':i,'path':str(p),'sha256':m.digest(p)})
   base={'frames':[self.row(0)]};(d/'frames_000.json').write_text(json.dumps(base));answers={}
   def call(folder,label,*args,**kw):
    self.assertEqual(len(kw['images']),1);v={'frames':[self.row(1)]};answers[label]=v;return v
   with patch('liveclip.doubao_product.call',side_effect=call) as net,patch('liveclip.sentence_production.verify_call',side_effect=lambda f,l,images:answers[l]):
    a=m.complete(d,'frames_000',rows,base,'原文',lambda:None)
    b=m.complete(d,'frames_000',rows,base,'原文',None)
    self.assertEqual(a,b);self.assertEqual(net.call_count,1);self.assertEqual(a,[self.row(0),self.row(1)])
 def test_missing_frame_preserves_official_product_binding(self):
  m=self.api()
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp);p=d/'1.jpg';p.write_bytes(b'x');rows=[{'id':1,'path':str(p),'sha256':m.digest(p)}];base={'frames':[]};(d/'frames_000.json').write_text(json.dumps(base));context={'official_color_name':'蓝色','authority':'user_confirmed'};answers={}
   def call(folder,label,prompt,*args,**kw):
    self.assertIn('official_color_name',prompt);self.assertIn('蓝色',prompt);v={'frames':[self.row(1)]};answers[label]=v;return v
   with patch('liveclip.doubao_product.call',side_effect=call) as net,patch('liveclip.sentence_production.verify_call',side_effect=lambda f,l,images:answers[l]):
    self.assertEqual(m.complete(d,'frames_000',rows,base,'原文',lambda:None,product_context=context),[self.row(1)])
    self.assertEqual(m.complete(d,'frames_000',rows,base,'原文',None,product_context=context),[self.row(1)]);self.assertEqual(net.call_count,1)
 def test_missing_output_exhausts_at_two_without_default_pass(self):
  m=self.api()
  with tempfile.TemporaryDirectory() as tmp:
   d=Path(tmp);p=d/'0.jpg';p.write_bytes(b'x');rows=[{'id':0,'path':str(p),'sha256':m.digest(p)}];base={'frames':[]};(d/'frames_000.json').write_text(json.dumps(base))
   with patch('liveclip.doubao_product.call',return_value={'frames':[]}) as net,patch('liveclip.sentence_production.verify_call',return_value={'frames':[]}):
    with self.assertRaisesRegex(ValueError,'budget exhausted'):m.complete(d,'frames_000',rows,base,'原文',lambda:None)
    self.assertEqual(net.call_count,2)
    with self.assertRaisesRegex(ValueError,'budget exhausted'):m.complete(d,'frames_000',rows,base,'原文',lambda:None)
    self.assertEqual(net.call_count,2)
