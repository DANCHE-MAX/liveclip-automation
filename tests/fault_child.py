"""Run a real stage in an isolated test root with mocked model transport."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch

from tests.fault_fixture import Fault,Gateway,record_effect
from liveclip.doubao_audio import atomic_json


def main():
    envelope=json.load(sys.stdin);job=envelope['job'];root=Path(job['root'])
    if json.loads((root/'TEST_ONLY.json').read_text()).get('synthetic_media') is not True:raise ValueError('Isolated fixture required')
    fault=Fault(root,envelope['fault']);gateway=Gateway(root,fault)
    import liveclip.doubao_audio as audio
    import liveclip.doubao_clips as pipeline
    from liveclip.temporal_pilot.runner import execute_step
    from liveclip.model import Client
    from liveclip.daily_clip_limit import DailyClipLimit
    original_atomic=audio.atomic_json;original_run=pipeline.run
    original_process=pipeline.subprocess.run;original_link=os.link;original_complete=DailyClipLimit.complete

    def save(path,value):
        original_atomic(path,value)
        p=Path(path)
        if p.parent.name=='model_cache' and value.get('status')=='sending' and value.get('response',{}).get('status')=='completed':
            fault.hit('review_response_saved' if value.get('image_sha256') else 'asr_response_saved' if value.get('audio_sha256') else 'selection_response_saved')
        if p.name=='semantic_result.json':fault.hit('semantic_saved')
        if p.name=='review_result.json':fault.hit('review_saved')
        if p.name=='review_report.json' and any(c.get('draft_ready') and not c.get('publish_intent') for c in value.get('accepted',[])):
            fault.hit('draft_verified')

    def process(args,*a,**kw):
        render='render' in args and any('media_pipeline.py' in str(x) for x in args)
        if render:
            with sqlite3.connect(root/'effects.sqlite3') as db:
                db.execute('CREATE TABLE IF NOT EXISTS renders(id INTEGER PRIMARY KEY,started INTEGER)')
                db.execute('INSERT INTO renders(started) VALUES(1)')
        value=original_process(args,*a,**kw)
        if render:fault.hit('draft_unverified')
        return value

    def link(src,dst,*a,**kw):
        if Path(dst).parent.name=='clips':record_effect(root,'publish')
        value=original_link(src,dst,*a,**kw)
        if Path(dst).parent.name=='clips':fault.hit('published_unregistered')
        return value

    def complete(self,*a,**kw):
        record_effect(root,'quota_complete')
        value=original_complete(self,*a,**kw);fault.hit('quota_committed');return value

    def run(*a,**kw):
        kw['request_interval']=0
        return original_run(*a,**kw)

    with ExitStack() as stack:
        for target,name,value in [(Client,'get_key',lambda self:'isolated-test-key'),(audio.urllib.request,'urlopen',gateway),
                                  (audio,'atomic_json',save),(pipeline,'atomic_json',save),(pipeline,'run',run),
                                  (pipeline.subprocess,'run',process),(os,'link',link),(DailyClipLimit,'complete',complete)]:
            stack.enter_context(patch.object(target,name,value))
        result=execute_step(job,envelope['step'])
        if envelope['step']=='admit' and result['status']=='ok':fault.hit('admit_receipt_lost')
        if envelope['step']=='register' and result['status']=='complete':fault.hit('register_receipt_lost')
    atomic_json(Path(envelope['result_path']),result)

if __name__=='__main__':main()
