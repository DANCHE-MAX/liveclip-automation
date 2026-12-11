import unittest
from contextlib import contextmanager
from unittest.mock import patch
from liveclip.post_upload import OfficialAdapter

class Tests(unittest.TestCase):
 def test_pause_while_waiting_for_slot_blocks_post_before_network(self):
  api=OfficialAdapter('test-token');paused=[]
  class Slot:
   def describe(self,*args):pass
  class Pacer:
   @contextmanager
   def request(self):paused.append(True);yield Slot()
  api.pacer=Pacer()
  def guard():
   if paused:raise RuntimeError('paused during queue wait')
  api.before_write=guard
  with patch('urllib.request.urlopen') as network:
   with self.assertRaises(RuntimeError):api.append('1','2','video','cover')
  network.assert_not_called()
