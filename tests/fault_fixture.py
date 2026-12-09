"""Test-only synthetic media/model fixtures. Never imported by production."""
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import time
from liveclip.doubao_audio import atomic_json
from liveclip.temporal_pilot.contracts import MODEL, REVISION, parse_job

TEXT='这件衣服的面料柔软，版型宽松。'
EXACT={'transcript':TEXT,'accept':True,'boundary_complete':True,'boundary_reason':'synthetic test fixture',
       'reason':'synthetic test fixture','candidate':{'first_id':0,'last_id':0,'kind':'product_explanation','complete':True,
       'product':'fixture','facts':[{'type':'material','quote':'面料柔软'},{'type':'fit','quote':'版型宽松'}],
       'information_score':4,'completeness_score':5,'filler_ratio':0,'reason':'fixture'},
       'visual_review':{'matches_product':True,'complete':True,'product_visible_ratio':1,'empty_ratio':0,'reason':'synthetic fixture, not actual garment review'}}
DECISIONS={'asr':{'transcript':TEXT*8,'segments':[{'id':0,'start':1,'end':9,'text':TEXT*8}]},
           'select':{'clips':[{'start':1,'end':9,'reason':'fixture','first_words':'这件衣服','last_words':'版型宽松。','semantic_complete':True,'semantic_evidence':'fixture'}]},'review':EXACT}


def record_effect(root,kind):
    with sqlite3.connect(Path(root)/'effects.sqlite3') as db:
        db.execute('CREATE TABLE IF NOT EXISTS effect_attempts(kind TEXT NOT NULL)')
        db.execute('INSERT INTO effect_attempts VALUES(?)',(kind,))

class Fault:
    def __init__(self,root,point):self.root=Path(root);self.point=point
    def hit(self,point):
        marker=self.root/'fault_hit.json'
        if self.point==point and not marker.exists():
            atomic_json(marker,{'point':point,'pid':os.getpid(),'time':time.time(),'method':'SIGKILL'})
            os.kill(os.getpid(),signal.SIGKILL)

class Gateway:
    def __init__(self,root,fault):self.root=Path(root);self.fault=fault;self.path=self.root/'effects.sqlite3'
    def __call__(self,request,timeout):
        body=json.loads(request.data);types={c['type'] for c in body['input'][0]['content']}
        kind='review' if 'input_image' in types else 'asr' if 'input_audio' in types else 'select'
        key=hashlib.sha256(request.data).hexdigest()
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS requests(key TEXT PRIMARY KEY,kind TEXT,count INTEGER NOT NULL)')
            db.execute('INSERT INTO requests VALUES(?,?,1) ON CONFLICT(key) DO UPDATE SET count=count+1',(key,kind))
        if kind=='asr':self.fault.hit('request_unknown')
        result={'id':'fixture-'+key,'model':MODEL,'status':'completed','usage':{'input_tokens':1,'output_tokens':1},
                'output':[{'content':[{'type':'output_text','text':json.dumps(DECISIONS[kind],ensure_ascii=False)}]}]}
        return io.BytesIO(json.dumps(result).encode())
    def counts(self):
        if not self.path.exists():return {}
        with sqlite3.connect(self.path) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='requests'").fetchone():return {}
            return dict(db.execute('SELECT kind,sum(count) FROM requests GROUP BY kind'))


def make_media(path):
    import imageio_ffmpeg
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-f','lavfi','-i','color=c=blue:s=64x64:r=25:d=360',
                    '-f','lavfi','-i','sine=frequency=440:sample_rate=16000:duration=360',
                    '-af',"volume=0:enable='between(t,0.8,1.1)+between(t,8.8,9.5)'",'-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(path)],check=True)


def make_job(root,media):
    from liveclip.clipping_sop import StepJournal,REQUIRED_CHECKS
    from liveclip.download_registry import DownloadRegistry
    root=Path(root).resolve();root.mkdir(parents=True,exist_ok=True)
    atomic_json(root/'TEST_ONLY.json',{'synthetic_media':True,'model_transport':'mock','real_paid_calls':0})
    source=root/'source.mp4';os.link(media,source)
    DownloadRegistry(root/'data/downloaded_windows.sqlite3').register_existing('fixture','2026-12-03T00:00:00+00:00',source)
    sha=hashlib.sha256(source.read_bytes()).hexdigest();proof=root/'fixture-proof.json'
    atomic_json(proof,{'source_sha256':sha,'test_fixture_only':True})
    journal=StepJournal(root/'steps.json')
    for step in range(1,7):journal.record(step,{k:True for k in REQUIRED_CHECKS[step]},[proof])
    job=parse_job({'source':str(source),'source_sha256':sha,'sop_state':str(journal.path),'model':MODEL,'pipeline_revision':REVISION},root)
    atomic_json(root/'job.json',job);return job
