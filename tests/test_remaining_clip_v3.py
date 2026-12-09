import unittest
from liveclip.remaining_clip_v3 import bounds, assess
class RemainingV3(unittest.TestCase):
 def test_short_rejected(self):
  with self.assertRaisesRegex(ValueError,'10'):bounds([{'id':0,'start':1,'end':5,'text':'a'}],0,0,20,[])
 def test_delivered_overlap_rejected(self):
  with self.assertRaisesRegex(ValueError,'delivered'):bounds([{'id':0,'start':1,'end':13,'text':'a'}],0,0,20,[(12,15)])
 def test_padding_not_cross_next_speech(self):
  s=[{'id':0,'start':1,'end':13,'text':'a'},{'id':1,'start':13.2,'end':15,'text':'b'}]
  a,b=bounds(s,0,0,20,[]);self.assertLess(b,13.2);self.assertGreater(b,13)
 def fixture(self):
  return {'accept':True,'opening_complete':True,'ending_complete':True,'same_product':True,'no_promotion':True,'information_score':4,'completeness_score':4,'facts':[{'first_word':0,'last_word':1,'type':'material'},{'first_word':2,'last_word':3,'type':'construction'}],'frames':[{'id':0,'product_visible':True,'empty':False,'matches_product':True,'reason':'detail'}],'reason':'完整'},[{'text':x} for x in ['面料','柔软','单层','里衬']]
 def test_ratio_score_is_model_error(self):
  d,w=self.fixture();d['information_score']=.9
  with self.assertRaisesRegex(ValueError,'scale'):assess(d,w,1)
 def test_conflicting_accept_is_model_error(self):
  d,w=self.fixture();d['ending_complete']=False
  with self.assertRaisesRegex(ValueError,'Contradict'):assess(d,w,1)
 def test_duplicate_facts_fail(self):
  d,w=self.fixture();d['facts'][1]=d['facts'][0]
  self.assertEqual(assess(d,w,1)['status'],'rejected')
 def test_missing_frame_is_model_error(self):
  d,w=self.fixture();d['frames']=[]
  with self.assertRaisesRegex(ValueError,'frame'):assess(d,w,1)
 def test_good_passes(self):
  d,w=self.fixture();self.assertEqual(assess(d,w,1)['status'],'accepted')
 def test_repair_options_only_valid_and_anchored(self):
  from liveclip.remaining_clip_v3 import repair_windows
  seg=[{'id':i,'start':i*5,'end':i*5+4,'text':str(i)} for i in range(8)]
  opts=repair_windows(seg,1,1,40,[(20,30)])
  self.assertTrue(opts)
  for x in opts:
   self.assertLessEqual(x['first_segment'],1);self.assertGreaterEqual(x['last_segment'],1)
   self.assertGreaterEqual(x['end']-x['start'],10);self.assertLessEqual(x['end']-x['start'],30)
   self.assertFalse(x['start']<30 and x['end']>20)
