"""One-shot worker reload at an exclusive clipping checkpoint."""
import fcntl,json,os,signal,subprocess,time,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from liveclip.doubao_audio import atomic_json
out=ROOT/'outputs/parallel-clipping-20261208/activation.json'
label=f'gui/{os.getuid()}/com.canotwait.liveclip.temporal-pilot.worker'
while True:
 with (ROOT/'outputs/workflow_locks/clipping.lock').open('a') as f:
  try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:time.sleep(1);continue
  # No stage holds the compatibility lock. Let launchd restart the worker.
  result=subprocess.run(['launchctl','kill','SIGTERM',label],capture_output=True,text=True)
  atomic_json(out,{'status':'restart_requested_at_safe_checkpoint','at':time.time(),'returncode':result.returncode})
  break
