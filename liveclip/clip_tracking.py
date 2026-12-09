"""Independent, local-only clip provenance and append-only observations."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3


def stamp():
    return datetime.now(timezone.utc).isoformat()


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(path, algorithm='sha256'):
    h=hashlib.new(algorithm)
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()


@contextmanager
def readonly(path):
    db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
    try:yield db
    finally:db.close()


class TrackingStore:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS clips(sha256 TEXT PRIMARY KEY,path TEXT,md5 TEXT,file_state TEXT,checked_at TEXT);
            CREATE TABLE IF NOT EXISTS destinations(account TEXT,sha256 TEXT,video_id TEXT,upload_status TEXT,
                material_id TEXT,first_confirmed TEXT,mapping_checked_at TEXT,PRIMARY KEY(account,sha256));
            CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY,kind TEXT,sha256 TEXT,account TEXT,
                path TEXT,observed_at TEXT,payload TEXT);
            CREATE TABLE IF NOT EXISTS issues(id TEXT PRIMARY KEY,code TEXT,sha256 TEXT,path TEXT,observed_at TEXT);
            CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY,started_at TEXT,finished_at TEXT,status TEXT,summary TEXT);
            CREATE TABLE IF NOT EXISTS observations(id INTEGER PRIMARY KEY,run_id INTEGER,account TEXT,sha256 TEXT,
                day TEXT,status TEXT,spend TEXT,gmv TEXT,orders TEXT,request_ids TEXT,error TEXT,collected_at TEXT);
            CREATE INDEX IF NOT EXISTS observation_key ON observations(account,sha256,day,id);
            ''')

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=10);db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()

    def evidence(self,kind,sha,path,payload,account=None):
        body=encoded(payload);identity=hashlib.sha256(encoded([kind,sha,account,str(path),payload]).encode()).hexdigest()
        with self.db() as db:db.execute('INSERT OR IGNORE INTO evidence VALUES(?,?,?,?,?,?,?)',
            (identity,kind,sha,account,str(path),stamp(),body))

    def issue(self,code,path='',sha=None):
        identity=hashlib.sha256(encoded([code,str(path),sha]).encode()).hexdigest()
        with self.db() as db:db.execute('INSERT OR IGNORE INTO issues VALUES(?,?,?,?,?)',(identity,code,sha,str(path),stamp()))

    def add_clip(self,sha,path):
        if not isinstance(sha,str) or not re.fullmatch('[a-f0-9]{64}',sha):
            self.issue('invalid_clip_hash',path);return
        p=Path(path) if path else None;md5=None;state='missing'
        if p and p.is_file():
            if digest(p)==sha:state='verified';md5=digest(p,'md5')
            else:state='changed';self.issue('file_hash_changed',p,sha)
        with self.db() as db:
            previous=db.execute('SELECT * FROM clips WHERE sha256=?',(sha,)).fetchone()
            if previous and previous['path']!=str(p) and state!='verified' and previous['path']:
                old_path=Path(previous['path'])
                if old_path.is_file() and digest(old_path)==sha:return
            db.execute('INSERT INTO clips VALUES(?,?,?,?,?) ON CONFLICT(sha256) DO UPDATE SET '
                "path=excluded.path,md5=CASE WHEN excluded.file_state='changed' THEN NULL ELSE COALESCE(excluded.md5,clips.md5) END,file_state=excluded.file_state,checked_at=excluded.checked_at",
                (sha,str(p) if p else None,md5,state,stamp()))

    def sync(self,root,allowed_accounts=None):
        root=Path(root)
        if allowed_accounts is None:
            from .clip_daily_report import accounts
            allowed_accounts=[a for a,n in accounts(root)]
        allowed=set(allowed_accounts);queue=root/'data/library_upload/queue.sqlite3'
        if queue.is_file():
            with readonly(queue) as db:rows=[dict(r) for r in db.execute('SELECT * FROM tasks')]
            for row in rows:
                if row['account'] not in allowed:continue
                self.add_clip(row['sha256'],row['path'])
                with self.db() as db:db.execute('INSERT INTO destinations(account,sha256,video_id,upload_status) VALUES(?,?,?,?) '
                    'ON CONFLICT(account,sha256) DO UPDATE SET video_id=excluded.video_id,upload_status=excluded.upload_status',
                    (row['account'],row['sha256'],row['video_id'],row['status']))
                self.evidence('upload_queue',row['sha256'],queue,{k:row[k] for k in ('path','status','video_id')},row['account'])
        else:self.issue('upload_queue_missing',queue)
        known={(d['account'],str(d['video_id'])):d for d in self.snapshot()['destinations'] if d['video_id']}
        paths={c['path']:c['sha256'] for c in self.snapshot()['clips'] if c['path']}
        # All report revisions remain evidence, including conflicts. Never execute report content.
        for p in sorted((root/'outputs').glob('**/review_report.json')):
            try:report=json.loads(p.read_text());assert isinstance(report,dict)
            except (ValueError,OSError,AssertionError):self.issue('unreadable_report',p);continue
            if report.get('status') not in ('complete','reviewed'):self.issue('review_'+str(report.get('status','unknown')),p)
            clips=report.get('accepted',[])
            if not isinstance(clips,list):self.issue('invalid_review',p);continue
            for i,c in enumerate(clips,1):
                if not isinstance(c,dict):continue
                path=Path(c.get('final_path') or p.parent/'clips'/f'clip_{i:02d}.mp4')
                sha=c.get('sha256') or paths.get(str(path))
                if not sha and path.is_file():sha=digest(path)
                if not sha:continue
                self.add_clip(sha,path)
                payload={k:report.get(k) for k in ('status','source','source_sha256','source_registration','provider','model','time_basis')}
                payload.update(report_sha256=digest(p),clip_index=i,clip={k:c.get(k) for k in
                    ('start','end','text','product','facts','reason','visual_review','boundary_review','asr_evidence')},
                    product_verification='unverified_description')
                self.evidence('review',sha,p,payload)
        audit_paths=[root/'data/library_upload/audit.jsonl',*sorted((root/'outputs').glob('qianchuan*/audit.jsonl'))]
        for p in audit_paths:
            if not p.is_file():continue
            with p.open() as stream:
                for line in stream:
                    try:event=json.loads(line)
                    except ValueError:self.issue('unreadable_audit',p);continue
                    if not isinstance(event,dict):continue
                    account=str(event.get('account',''));vid=event.get('video_id')
                    matches=event.get('matches',[]) if isinstance(event.get('matches',[]),list) else []
                    vids=[str(vid)] if vid else [str(x.get('id')) for x in matches if isinstance(x,dict) and x.get('id')]
                    for video in vids:
                        dest=known.get((account,video))
                        if not dest:continue
                        sha=dest['sha256'];mid=event.get('material_id')
                        for match in matches:
                            if isinstance(match,dict) and str(match.get('id'))==video:mid=match.get('material_id') or mid
                        verified=event.get('event')=='verified' or event.get('status') in ('verified','already_present')
                        when=str(event.get('time',''))[:10]
                        try:
                            from datetime import date
                            date.fromisoformat(when)
                        except ValueError:when=None
                        conflict=False
                        with self.db() as db:
                            if verified and when:db.execute('UPDATE destinations SET first_confirmed=CASE WHEN first_confirmed IS NULL OR first_confirmed>? THEN ? ELSE first_confirmed END WHERE account=? AND sha256=?',(when,when,account,sha))
                            if mid and dest['upload_status']=='confirmed':
                                prior=db.execute('select material_id from destinations where account=? and sha256=?',(account,sha)).fetchone()[0]
                                if prior and prior!=str(mid):conflict=True
                                else:db.execute('UPDATE destinations SET material_id=? WHERE account=? AND sha256=?',(str(mid),account,sha))
                        if conflict:self.issue('material_mapping_conflict',p,sha)
                        self.evidence('upload_audit',sha,p,{'event':event.get('event') or event.get('status'),'video_id':video,
                            'material_id':str(mid) if mid else None,'time':event.get('time'),'request_id':event.get('request_id'),
                            'verification':'historical_readback' if verified else 'historical_response'},account)
        for p in [root/'data/post_upload/state.json',*sorted((root/'outputs').glob('**/delivery_state.json'))]:
            if not p.is_file():continue
            try:data=json.loads(p.read_text());assert isinstance(data,dict)
            except (ValueError,OSError,AssertionError):self.issue('unreadable_state',p);continue
            if p.name=='state.json':
                for sha,c in data.get('clips',{}).items():
                    for account,row in c.get('accounts',{}).items():
                        if account not in allowed or (account,str(row.get('video_id'))) not in known:continue
                        self.evidence('historical_platform',sha,p,{k:row.get(k) for k in
                            ('video_id','library_readback','tag','plans','plan_snapshot_at','required_plan_ids')},account)
            else:
                clips=data.get('clips',[])
                if not isinstance(clips,list):continue
                for c in clips:
                    if not isinstance(c,dict) or not c.get('sha256'):continue
                    self.evidence('delivery',c['sha256'],p,{'status':data.get('status'),'archives':{
                        k:{f:v.get(f) for f in ('path','status','sha256','count')} for k,v in data.get('archives',{}).items() if isinstance(v,dict)},
                        'source_report':c.get('source_report'),'receipt_kind':'historical_delivery_state'})
        # Read source registrations separately, preserving their actual status and hash.
        registry=root/'data/downloaded_windows.sqlite3'
        if registry.is_file():
            imported_reviews=[e for e in self.snapshot()['evidence'] if e['kind']=='review']
            with readonly(registry) as db:
                for row in db.execute('SELECT * FROM windows'):
                    value=dict(row)
                    for e in imported_reviews:
                        if e['kind']=='review' and e['payload'].get('source')==value.get('path'):
                            self.evidence('source_registry',e['sha256'],registry,value)
        view=self.snapshot()
        for clip in view['clips']:
            reviews=[e for e in view['evidence'] if e['kind']=='review' and e['sha256']==clip['sha256']]
            sources={(e['payload'].get('source'),encoded(e['payload'].get('clip',{}).get('start')),encoded(e['payload'].get('clip',{}).get('end'))) for e in reviews}
            if len(sources)>1:self.issue('source_conflict',sha=clip['sha256'])
            if not reviews:self.issue('source_review_missing',sha=clip['sha256'])
        return self.snapshot()

    def snapshot(self):
        with self.db() as db:
            result={t:[dict(r) for r in db.execute('SELECT * FROM '+t)] for t in
                ('clips','destinations','evidence','issues','runs','observations')}
        for e in result['evidence']:e['payload']=json.loads(e['payload'])
        return result
