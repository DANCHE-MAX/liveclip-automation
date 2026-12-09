#!/usr/bin/env python3
"""Local conditional notice. No advertising calls. Bot sender performs independent readback."""
import sys,json,fcntl,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from liveclip.material_worker import Queue
from liveclip.material_notice import tick
from liveclip.doubao_audio import atomic_json
from liveclip.clip_progress import Progress
FOLDER=ROOT/'data/material_worker/notices/zip-upload-tag-20261208'

def main():
 with (FOLDER/'lock').open('a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  spec=json.loads((FOLDER/'authorized.json').read_text());q=Queue(ROOT/'data/material_worker')
  def send(key,text):
   p=Progress(ROOT)
   if any(p.config.get(k)!=spec[k] for k in ('app_id','chat_id','profile')):raise ValueError('Pinned bot/group configuration changed')
   # Existing sender persists intent and receipt; uncertain writes never repeat.
   return p.send(key,text)
  result=tick(FOLDER,spec,q.get,send);atomic_json(FOLDER/'status.json',result);print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':
 try:main()
 except Exception as e:
  atomic_json(FOLDER/'status.json',{'status':'blocked','error':str(e) if isinstance(e,RuntimeError) else type(e).__name__});raise
