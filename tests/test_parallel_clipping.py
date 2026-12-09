import tempfile,unittest
from pathlib import Path
from liveclip.parallel_clipping import stage_slot
class Tests(unittest.TestCase):
 def test_two_sources_allowed_same_source_and_third_blocked(self):
  with tempfile.TemporaryDirectory() as t:
   r=Path(t)
   with stage_slot(r,'a'*64),stage_slot(r,'b'*64):
    with self.assertRaises(BlockingIOError):
     with stage_slot(r,'a'*64):pass
    with self.assertRaises(BlockingIOError):
     with stage_slot(r,'c'*64):pass
   with stage_slot(r,'c'*64):pass
 def test_exclusive_cleanup_lock_blocks_new_stages(self):
  import fcntl
  with tempfile.TemporaryDirectory() as t:
   r=Path(t);p=r/'outputs/workflow_locks/clipping.lock';p.parent.mkdir(parents=True)
   with p.open('a') as f:
    fcntl.flock(f,fcntl.LOCK_EX)
    with self.assertRaises(BlockingIOError):
     with stage_slot(r,'a'*64):pass

 def test_render_stays_serial(self):
  from liveclip.parallel_clipping import render_slot
  from concurrent.futures import ThreadPoolExecutor
  import time,threading
  with tempfile.TemporaryDirectory() as t:
   r=Path(t);barrier=threading.Barrier(2);active=[0];peak=[0]
   def run():
    barrier.wait(timeout=2)
    with render_slot(r):
     active[0]+=1;peak[0]=max(peak[0],active[0]);time.sleep(.03);active[0]-=1
   with ThreadPoolExecutor(2) as pool:list(pool.map(lambda _:run(),range(2)))
   self.assertEqual(peak[0],1)
