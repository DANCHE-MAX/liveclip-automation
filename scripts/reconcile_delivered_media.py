"""Local-only recovery job; no model calls, uploads or messages."""
import sys,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from liveclip.reconciled_delivery_cleanup import reconcile
from liveclip.media_lifecycle import sweep
from liveclip.doubao_audio import atomic_json
out=ROOT/'outputs/cleanup-alignment-20261208/result.json'
if out.exists() and json.loads(out.read_text()).get('status')=='complete':raise SystemExit(0)
try:
 staged=reconcile(ROOT,ROOT/'outputs/remaining-clips-10-30s-20261208/feishu_delivery')
 result=sweep(ROOT)
 atomic_json(out,{'status':'complete' if not result['blocked'] else 'blocked','staging':staged,'cleanup':result})
except BlockingIOError:
 atomic_json(out,{'status':'waiting_for_safe_checkpoint','reason':'clipping or delivery resource busy; retry in 30 seconds'})
except Exception as e:
 atomic_json(out,{'status':'blocked','reason':str(e)})
 raise
