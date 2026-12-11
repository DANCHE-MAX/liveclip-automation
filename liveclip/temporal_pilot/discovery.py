"""Persistent download discovery. No model calls; default mode is detect only."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from .contracts import MODEL, REVISION, parse_job, local_file
from .runner import validate_source, validate_source_journal, inspect_prior
from .gates import read
from liveclip.clipping_sop import digest, require_phase_gate
from liveclip.doubao_audio import atomic_json
from liveclip.workflow_locks import check_control, WorkflowHeld

ROOT=Path(__file__).resolve().parents[2]
MODES=('detect','auto','paused')


def mode_at(root):
    path=Path(root)/'data/temporal_pilot/discovery.sqlite3'
    if not path.exists():
        if (path.parent/'discovery_initialized.json').exists():raise ValueError('Configured discovery database missing')
        return 'detect'
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=10) as db:
        row=db.execute("SELECT value FROM settings WHERE name='mode'").fetchone()
    if not row or row[0] not in MODES:raise ValueError('Invalid discovery mode; reconcile configuration')
    return row[0]


def file_stamp(stat):
    return json.dumps([stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns])


def check_execution(root):
    check_control(root)
    try:mode=mode_at(Path(root).resolve())
    except (ValueError,sqlite3.Error):raise WorkflowHeld('Discovery configuration unreadable') from None
    if mode=='paused':raise WorkflowHeld('Discovery safety pause')


class Discovery:
    def __init__(self,root,clock=time.time,submit=None):
        self.root=Path(root).resolve();self.clock=clock
        self.base=self.root/'data/temporal_pilot';self.base.mkdir(parents=True,exist_ok=True)
        self.path=self.base/'discovery.sqlite3';self.registry=self.root/'data/downloaded_windows.sqlite3'
        self.inbox=self.base/'inbox';self.inbox.mkdir(exist_ok=True)
        self.submit=submit or self._submit
        with self.lock('discovery_init'):
            existed=self.path.exists()
            if existed or (self.base/'discovery_initialized.json').exists():mode_at(self.root)
            with self.db() as db:
                db.execute('CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY,value TEXT NOT NULL)')
                if not existed:db.execute("INSERT INTO settings VALUES('mode','detect')")
                db.execute('CREATE TABLE IF NOT EXISTS observed(sha TEXT PRIMARY KEY,path TEXT NOT NULL,historical INTEGER NOT NULL,stamp TEXT,stable_since REAL,status TEXT NOT NULL,detail TEXT NOT NULL,manifest TEXT,attempts INTEGER NOT NULL DEFAULT 0)')
            atomic_json(self.base/'discovery_initialized.json',{'initialized':True})

    def db(self):
        db=sqlite3.connect(self.path,timeout=30);db.row_factory=sqlite3.Row;return db

    @contextmanager
    def lock(self,name,nonblocking=False):
        with (self.base/(name+'.lock')).open('a') as handle:
            fcntl.flock(handle,fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0));yield

    def set_mode(self,mode):
        if mode not in MODES:raise ValueError('Mode must be detect, auto or paused')
        # Serialize with submission, so after this returns no new start RPC can begin.
        with self.lock('discovery_control'),self.db() as db:
            db.execute("UPDATE settings SET value=? WHERE name='mode'",(mode,))
        return self.status()

    def status(self):
        with self.db() as db:
            counts={r[0]:r[1] for r in db.execute('SELECT status,count(*) FROM observed GROUP BY status')}
            rows=[dict(r) for r in db.execute('SELECT sha,path,status,detail,attempts FROM observed ORDER BY sha')]
        heartbeat=self.base/'discovery_heartbeat.json'
        return {'mode':mode_at(self.root),'counts':counts,'sources':rows,
                'heartbeat':read(heartbeat) if heartbeat.exists() else None}

    def rows(self):
        with sqlite3.connect(self.registry.as_uri()+'?mode=ro',uri=True,timeout=10) as db:
            return db.execute("SELECT path,sha256 FROM windows WHERE status='complete' ORDER BY stream,peak").fetchall()

    def handoff(self,source,sop_state):
        source=local_file(str(Path(source).absolute()),self.root)
        sop=local_file(str(Path(sop_state).absolute()),self.root);sha=digest(source)
        if (str(source),sha) not in self.rows():raise ValueError('Source lacks completed download registration')
        validate_source_journal(sop,sha)
        journal=read(sop)
        if len(journal['steps'])!=6:raise ValueError('Download handoff needs exactly six completed source steps')
        folder=self.inbox/sha;folder.mkdir(exist_ok=True)
        # Freeze the source journal for this consumer. Never append to producer's journal.
        with self.lock('discovery_handoff'):
            target=folder/'steps.json';manifest=folder/'manifest.json'
            value={'source':str(source),'source_sha256':sha,'sop_state':str(target),'model':MODEL,'pipeline_revision':REVISION}
            if manifest.exists():
                existing=read(manifest);processor=existing.get('processor')
                if {k:v for k,v in existing.items() if k!='processor'}!=value or processor not in (None,'audio_grounded_v1','doubao_product_v1','speech_sentence_pause_v2'):raise ValueError('Existing handoff differs')
                from ..production_pipeline import enroll_handoff
                enroll_handoff(self.root,manifest)
                from ..acquisition_cycle import record_handoff
                record_handoff(self.root,source,sha,manifest)
                return str(manifest)
            if target.exists() and read(target)!=journal:raise ValueError('Existing handoff journal differs')
            processor_config=self.root/'config/temporal_processor.json'
            selected=read(processor_config).get('processor') if processor_config.exists() else 'speech_sentence_pause_v2'
            if selected not in ('audio_grounded_v1','doubao_product_v1','speech_sentence_pause_v2'):raise ValueError('Unknown configured processor')
            value['processor']=selected
            atomic_json(target,journal)
            from ..production_pipeline import reserve_handoff
            reserve_handoff(self.root,value)
            atomic_json(manifest,value)
            from ..production_pipeline import enroll_handoff
            enroll_handoff(self.root,manifest)
            from ..acquisition_cycle import record_handoff
            record_handoff(self.root,source,sha,manifest)
        return str(manifest)

    def record(self,sha,status,detail=''):
        with self.db() as db:db.execute('UPDATE observed SET status=?,detail=? WHERE sha=?',(status,detail,sha))

    def eligibility(self,job):
        validate_source(job)
        # Do not exclude our own uncertain start: stable identity makes its retry safe.
        path=self.root/'data/source_runs.sqlite3'
        if path.exists():
            with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
                tables={x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                owned=db.execute('SELECT owner,output FROM owners WHERE sha=? AND model=?',(job['source_sha256'],MODEL)).fetchone() if 'owners' in tables else None
                paid=db.execute('SELECT output FROM runs WHERE sha=? AND model=?',(job['source_sha256'],MODEL)).fetchone() if 'runs' in tables else None
                if owned and owned!=(job['id'],job['output']) or paid and not owned:
                    raise ValueError('Source belongs to a previous paid workflow')
        inspect_prior(job)

    def scan(self):
        with self.lock('discovery_scan',True):
            try:
                mode_at(self.root)
                try:
                    before=self.registry.stat();rows=self.rows();after=self.registry.stat()
                    registry_identity=json.dumps([after.st_dev,after.st_ino])
                    if (before.st_dev,before.st_ino)!=(after.st_dev,after.st_ino):raise ValueError('Registry changed during scan')
                except Exception:
                    with self.db() as db:db.execute("INSERT OR REPLACE INTO settings VALUES('registry_recovery','1')")
                    raise
                now=self.clock()
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    first=db.execute("SELECT 1 FROM settings WHERE name='baseline'").fetchone() is None
                    previous=db.execute("SELECT value FROM settings WHERE name='registry_identity'").fetchone()
                    recovering=db.execute("SELECT 1 FROM settings WHERE name='registry_recovery'").fetchone() is not None or bool(previous and previous[0]!=registry_identity)
                    baseline=first or recovering
                    for path,sha in rows:
                        if not path or not sha:continue
                        db.execute('INSERT OR IGNORE INTO observed(sha,path,historical,status,detail) VALUES(?,?,?,?,?)',
                                   (sha,path,int(baseline),'historical' if baseline else 'discovered','Initial/recovered registry baseline; no automatic replay' if baseline else ''))
                    db.execute("INSERT OR IGNORE INTO settings VALUES('baseline',?)",(str(now),))
                    db.execute("INSERT OR REPLACE INTO settings VALUES('registry_identity',?)",(registry_identity,))
                    db.execute("DELETE FROM settings WHERE name='registry_recovery'")
                    active=[dict(r) for r in db.execute("SELECT * FROM observed WHERE historical=0 AND status!='submitted'")]
                current=set(rows)
                for row in active:
                    try:self.inspect(row,current,now)
                    except Exception as exc:self.record(row['sha'],'blocked',type(exc).__name__+': '+str(exc)[:400])
                with self.db() as db:counts={r[0]:r[1] for r in db.execute('SELECT status,count(*) FROM observed GROUP BY status')}
                result={'status':'ok','mode':mode_at(self.root),'completed_at':self.clock(),'registered_complete':len(rows),'counts':counts}
            except Exception as exc:
                atomic_json(self.base/'discovery_heartbeat.json',{'status':'error','completed_at':self.clock(),'error_type':type(exc).__name__})
                raise
            atomic_json(self.base/'discovery_heartbeat.json',result);return result

    def inspect(self,row,current,now):
        sha=row['sha'];source=local_file(row['path'],self.root)
        if (str(source),sha) not in current:raise ValueError('Download registration no longer complete or changed')
        stat=source.stat();stamp=file_stamp(stat)
        if stamp!=row['stamp']:
            with self.db() as db:db.execute('UPDATE observed SET stamp=?,stable_since=?,status=?,detail=? WHERE sha=?',(stamp,now,'stabilizing','Waiting for unchanged file across 60 seconds',sha))
            return
        if now-row['stable_since']<60:return
        manifest=self.inbox/sha/'manifest.json'
        if not manifest.exists():self.record(sha,'waiting_handoff','Need source SOP steps 1-6 and handoff');return
        job=parse_job(read(manifest),self.root)
        if job['source']!=str(source) or job['source_sha256']!=sha:raise ValueError('Handoff source differs')
        if job['sop_state']!=str(self.inbox/sha/'steps.json'):raise ValueError('Handoff must use canonical copied journal')
        self.eligibility(job)
        if file_stamp(source.stat())!=stamp:raise ValueError('Source changed during validation')
        frozen=json.dumps(job,sort_keys=True)
        if row['manifest'] and row['manifest']!=frozen:raise ValueError('Manifest changed after submission intent')
        self.record(sha,'ready','Validated; awaiting auto mode' if mode_at(self.root)!='auto' else '')
        with self.lock('discovery_control'):
            if mode_at(self.root)!='auto':return
            check_execution(self.root)
            with self.db() as db:
                db.execute('UPDATE observed SET manifest=?,status=?,attempts=attempts+1 WHERE sha=?',(frozen,'submitting',sha))
            try:
                snapshot=self.base/'submissions'/sha/'manifest.json'
                if snapshot.exists():
                    if read(snapshot)!=job:raise ValueError('Frozen submission differs')
                else:atomic_json(snapshot,job)
                result=self.submit(snapshot)
                if result.get('id') not in (None,job['id']):raise ValueError('Submission returned different identity')
                if result['status'] in ('submitted','already_submitted','already_finished'):
                    if result.get('id')!=job['id']:raise ValueError('Success receipt lacks matching workflow ID')
                    self.record(sha,'submitted',json.dumps(result,ensure_ascii=False))
                else:self.record(sha,'submission_waiting',json.dumps(result,ensure_ascii=False))
            except Exception as exc:
                self.record(sha,'submission_unknown',type(exc).__name__+'; retry only same workflow identity')

    def _submit(self,manifest):
        env={**os.environ,'PYTHONPATH':str(self.root)+os.pathsep+os.environ.get('PYTHONPATH','')}
        result=subprocess.run([sys.executable,'-m','liveclip.temporal_pilot.cli','submit',str(manifest)],cwd=self.root,env=env,capture_output=True,text=True,timeout=120,check=True)
        return json.loads(result.stdout)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT)
    sub=parser.add_subparsers(dest='action',required=True)
    for action in ('scan','run','status'):sub.add_parser(action)
    sub.add_parser('mode').add_argument('value',choices=MODES)
    hand=sub.add_parser('handoff');hand.add_argument('source',type=Path);hand.add_argument('sop_state',type=Path)
    args=parser.parse_args();d=Discovery(args.root)
    if args.action=='run':
        while True:
            started=time.monotonic()
            try:print(json.dumps(d.scan(),ensure_ascii=False),flush=True)
            except Exception as exc:print(json.dumps({'status':'scan_error','error_type':type(exc).__name__}),flush=True)
            time.sleep(max(1,60-(time.monotonic()-started)))
    else:
        if args.action=='status':result=d.status()
        elif args.action=='mode':result=d.set_mode(args.value)
        elif args.action=='handoff':result={'manifest':d.handoff(args.source,args.sop_state)}
        else:result=d.scan()
        print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
