import unittest
from liveclip.doubao_clips import require_boundary,ReviewIncomplete
class RejectedBoundaryTests(unittest.TestCase):
 def test_explicit_rejection_needs_no_acceptance_boundary_reason(self):
  r={'transcript':'我觉得好可爱','accept':False,'reason':'只有夸赞，无商品信息','boundary_complete':True,'boundary_reason':''}
  try:require_boundary(r)
  except ReviewIncomplete:self.fail('Explicit evidenced rejection must be a rejection, not incomplete')
  except ValueError as e:self.assertEqual(str(e),'只有夸赞，无商品信息')
  else:self.fail('Rejected clip passed')
 def test_acceptance_still_requires_boundary_evidence(self):
  with self.assertRaises(ReviewIncomplete):require_boundary({'transcript':'具体商品信息','accept':True,'reason':'通过','boundary_complete':True,'boundary_reason':''})
 def test_rejection_without_reason_remains_incomplete(self):
  with self.assertRaises(ReviewIncomplete):require_boundary({'transcript':'内容','accept':False,'reason':'  ','boundary_complete':True,'boundary_reason':''})
 def test_truthy_string_is_not_rejection(self):
  with self.assertRaises(ReviewIncomplete):require_boundary({'transcript':'内容','accept':'false','reason':'无商品信息','boundary_complete':True,'boundary_reason':''})
 def test_missing_transcript_stays_incomplete(self):
  with self.assertRaises(ReviewIncomplete):require_boundary({'accept':False,'reason':'无商品信息'})
