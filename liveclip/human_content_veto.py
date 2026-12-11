"""Manual rejection is authoritative; content relaxation never revokes it."""
import json,re
from pathlib import Path
CONFIG=Path(__file__).resolve().parents[1]/'config/human_content_decisions.json'
def check(video_sha256,config=None):
 if config is None:
  if not CONFIG.exists():return
  config=json.loads(CONFIG.read_text())
 values=config.get('rejected_video_sha256')
 if config.get('version')!='human_content_v1' or not isinstance(values,list) or any(not isinstance(x,str) or not re.fullmatch('[0-9a-f]{64}',x) for x in values):raise ValueError('Human content veto requires reconciliation')
 if video_sha256 in values:raise ValueError('Human rejected candidate; automatic content relaxation cannot admit it')
