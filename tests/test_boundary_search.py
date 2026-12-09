import unittest
from liveclip.boundary_search import tail_state, propose_end
class BoundarySearchTests(unittest.TestCase):
 def test_extra_words_only_move_end_earlier(self):
  ref='前面商品介绍我们都可以去试一试一号链接';actual=ref+'感谢所有小宝下单'
  self.assertEqual(tail_state(ref,actual)['state'],'extra')
  n=propose_end(47.87,ref,actual,0,47.87)
  self.assertLess(n,47.87);self.assertGreater(n,0)
 def test_missing_tail_only_moves_later_within_upper(self):
  ref='前面商品介绍我们都可以去试一试一号链接';actual=ref[:-4]
  self.assertEqual(tail_state(ref,actual)['state'],'missing_or_mismatch')
  self.assertTrue(40<propose_end(40,ref,actual,40,47.87)<47.87)
 def test_exact_tail_stops_but_extra_speech_fails(self):
  ref='前面商品介绍我们都可以去试一试一号链接'
  self.assertEqual(tail_state(ref,ref+'。')['state'],'aligned')
  with self.assertRaises(ValueError):propose_end(44,ref,ref,0,47.87)
 def test_ambiguous_tail_and_empty_transcript_rejected(self):
  ref='前面商品介绍我们都可以去试一试一号链接'
  with self.assertRaises(ValueError):tail_state(ref,ref+ref)
  with self.assertRaises(ValueError):tail_state(ref,'')
