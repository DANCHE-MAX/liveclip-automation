"""Clip-side adapter for the shared, application-aware Qianchuan lane."""
import json
from pathlib import Path
import time
from .shared_api_gate import SharedGate,DEFAULT_ROOT,INTERVAL

INTERVAL_SECONDS=INTERVAL
DEFAULT_APP_ID='1870587364654451'
LEGACY_STATE=Path(__file__).resolve().parents[1]/'data/api_pacing/requests.json'


class RequestPacer:
    def __init__(self,path=None,*,app_id=DEFAULT_APP_ID,priority=5,now=time.time,sleep=time.sleep):
        self.path=Path(path) if path is not None else LEGACY_STATE
        root=Path(path).parent/(Path(path).name+'.shared') if path is not None else None
        self.gate=SharedGate(root,app_id,priority=priority,clock=now,sleep=sleep,max_wait=600,traffic_class="bulk")

    def request(self,remaining=None):
        # Preserve any existing local wait, including a deliberately longer one.
        if self.path.exists():
            try:until=json.loads(self.path.read_text())['next_allowed_at']
            except (ValueError,KeyError,TypeError):raise RuntimeError('pacing_state_invalid') from None
            self.gate.defer_until(until,remaining)
        return self.gate.request(remaining)
