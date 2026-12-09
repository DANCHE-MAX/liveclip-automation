import unittest,tempfile,json
from pathlib import Path
from liveclip.visual_color_binding import binding,validate_frames
class Tests(unittest.TestCase):
 def test_binding_rejects_another_clip(self):
  with tempfile.TemporaryDirectory() as t:
   p=Path(t)/'binding.json';p.write_text(json.dumps({'version':'official_color_name_v1','video_sha256':'other','official_color_name':'蓝色','authority':'user_confirmed','statement':'官方颜色名就是蓝色'}))
   with self.assertRaises(ValueError):binding({'sha256':'actual','visual_product_binding':str(p)})
 def test_binding_requires_explicit_authority(self):
  with tempfile.TemporaryDirectory() as t:
   p=Path(t)/'binding.json';p.write_text(json.dumps({'version':'official_color_name_v1','video_sha256':'actual','official_color_name':'蓝色','authority':'model_inferred','statement':'看起来是蓝色'}))
   with self.assertRaises(ValueError):binding({'sha256':'actual','visual_product_binding':str(p)})
 def test_incomplete_or_uncertain_frames_never_pass(self):
  rows=[{'id':0},{'id':1}];good=[{'id':i,'product_visible':True,'matches_product':True,'empty':False,'uncertain':False,'reason':'结构可见且一致'} for i in range(2)]
  self.assertTrue(validate_frames(rows,good));self.assertFalse(validate_frames(rows,[{**g,'uncertain':True} for g in good]))
  with self.assertRaises(ValueError):validate_frames(rows,good[:1])
if __name__=='__main__':unittest.main()
