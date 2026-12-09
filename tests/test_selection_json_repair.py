import tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
from liveclip.selection_json_repair import choose
class Tests(unittest.TestCase):
 def test_invalid_json_uses_separate_bounded_node(self):
  with tempfile.TemporaryDirectory() as t:
   seed=Mock(side_effect=[ValueError('Invalid Ark JSON; preserve receipt, no automatic retry'),{'choices':[]}])
   self.assertEqual(choose(Path(t),'choose_0','p',{},lambda:None,seed),{'choices':[]})
   self.assertEqual(seed.call_args_list[1].args[1],'choose_0_json_repair_01')
 def test_other_error_not_retried(self):
  with tempfile.TemporaryDirectory() as t:
   seed=Mock(side_effect=ValueError('identity changed'))
   with self.assertRaises(ValueError):choose(Path(t),'choose_0','p',{},lambda:None,seed)
   self.assertEqual(seed.call_count,1)
