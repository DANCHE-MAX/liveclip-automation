import unittest
class VisualContextTests(unittest.TestCase):
 def frame(self,i=9,**kw):return {'id':i,'product_visible':False,'matches_product':False,'empty':False,'uncertain':True,'reason':'局部看不清',**kw}
 def test_window_clamped_and_nearby_suspects_merged(self):
  from liveclip.visual_context import windows
  w=windows([self.frame(0),self.frame(2),self.frame(19)],20)
  self.assertEqual([(x['start'],x['end'],x['target_ids']) for x in w],[(0,4,[0,2]),(17,19.95,[19])])
 def test_unknown_after_context_still_holds(self):
  from liveclip.visual_context import reconcile
  original=[self.frame()];finding={**self.frame(),'intent':'uncertain','evidence_ids':[0,1]}
  r=reconcile(original,[{'target_ids':[9],'sample_ids':[0,1],'decision':{'findings':[finding]}}])
  self.assertEqual(r['status'],'needs_reconciliation')
 def test_context_can_confirm_folded_same_garment_without_changing_thresholds(self):
  from liveclip.visual_context import reconcile
  f=self.frame(product_visible=True,matches_product=True,uncertain=False,reason='前后均为同一外套，当前为折叠展示')
  r=reconcile([self.frame()],[{'target_ids':[9],'sample_ids':[0,1],'decision':{'findings':[{**f,'intent':'product_demonstration','evidence_ids':[0,1]}]}}])
  self.assertEqual(r['status'],'resolved');self.assertTrue(r['frames'][0]['product_visible'])
 def test_invented_evidence_or_missing_target_rejected(self):
  from liveclip.visual_context import reconcile
  for findings in ([],[{**self.frame(),'intent':'product_demonstration','evidence_ids':[999]}]):
   with self.assertRaises(ValueError):reconcile([self.frame()],[{'target_ids':[9],'sample_ids':[0,1],'decision':{'findings':findings}}])
 def test_confirmed_unrelated_is_not_cleared_by_neighbouring_product(self):
  from liveclip.visual_context import reconcile
  f={**self.frame(uncertain=False),'intent':'unrelated','evidence_ids':[0,1]}
  r=reconcile([self.frame()],[{'target_ids':[9],'sample_ids':[0,1],'decision':{'findings':[f]}}])
  self.assertEqual(r['status'],'rejected')
 def test_only_one_new_context_request_per_checkpoint_and_no_audio(self):
  import tempfile,json,hashlib
  from pathlib import Path
  from unittest.mock import patch
  from liveclip.visual_context import review
  with tempfile.TemporaryDirectory() as d:
   p=Path(d);f=p/'image.jpg';f.write_bytes(b'image');row={'id':0,'path':str(f),'sha256':hashlib.sha256(b'image').hexdigest(),'requested_seconds':0}
   manifest=[{**row,'id':i} for i in range(10)];(p/'frame_manifest.json').write_text(json.dumps(manifest))
   frames=[self.frame(i,product_visible=True,matches_product=True,uncertain=False) for i in range(10)]
   frames[0]=self.frame(0);frames[9]=self.frame(9)
   response={'findings':[{**self.frame(0),'intent':'uncertain','evidence_ids':[0]}]}
   with patch('liveclip.sentence_production.review_visual',return_value={'frames':frames}),patch('liveclip.visual_context.samples',return_value=[row]),patch('liveclip.sentence_production.call',return_value=response) as call:
    result=review({'video':'unused','sha256':'a'*64,'reference':'外套','duration':10},p,lambda:None)
    self.assertEqual(result['status'],'reviewing');self.assertEqual(call.call_count,1);self.assertIsNone(call.call_args.args[3]);self.assertEqual(len(call.call_args.kwargs['images']),2)
