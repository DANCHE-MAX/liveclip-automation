"""Two original stages, one local render, exclusive cleanup compatibility."""
import fcntl,hashlib,time
from pathlib import Path
from contextlib import contextmanager,ExitStack
from .workflow_locks import check_control

@contextmanager
def stage_slot(root,source_sha):
 root=Path(root);base=root/'outputs/workflow_locks';base.mkdir(parents=True,exist_ok=True)
 with ExitStack() as stack:
  check_control(root)
  # Shared stages still block old serial clients, cleanup and maintenance (EX).
  f=stack.enter_context((base/'clipping.lock').open('a'))
  fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
  p=base/('source_'+hashlib.sha256(source_sha.encode()).hexdigest()+'.lock')
  f=stack.enter_context(p.open('a'));fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
  slot=None
  for n in range(2):
   f=(base/f'clip_slot_{n}.lock').open('a')
   try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
   except BlockingIOError:f.close();continue
   slot=stack.enter_context(f);break
  if slot is None:raise BlockingIOError('Two original stages already active')
  check_control(root);yield

@contextmanager
def render_slot(root,check=lambda:None):
 p=Path(root)/'outputs/workflow_locks/local_render.lock';p.parent.mkdir(parents=True,exist_ok=True)
 with p.open('a') as f:
  while True:
   check()
   try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);break
   except BlockingIOError:time.sleep(.5)
  check();yield
