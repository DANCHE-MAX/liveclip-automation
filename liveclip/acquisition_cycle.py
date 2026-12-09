"""Five-source acquisition admission and durable, read-only downstream feedback.

The ledger lives in the download registry so claiming a slot and reserving the
window commit together. This module never invokes a model, browser or network.
"""
import argparse
import json
import sqlite3
import time
import uuid
import fcntl
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from .doubao_audio import atomic_json

ACCOUNT = '1795124141125659'


class CycleBlocked(RuntimeError):
    pass


def registry_root(path):
    p = Path(path).resolve()
    return p.parent.parent if p.parent.name == 'data' else None


def policy(root, db=None):
    if root is None:
        return None
    p = Path(root)/'config/acquisition_cycle.json'
    initialized = (Path(root)/'data/video_acquisition/cycle_identity.json').exists() or (db is not None and db.execute("SELECT 1 FROM sqlite_master WHERE name='acquisition_cycle_meta'").fetchone())
    if not p.exists():
        if initialized:
            raise CycleBlocked('Acquisition cycle policy missing; reconcile before downloads')
        return None
    try:
        if p.is_symlink(): raise ValueError('Symlink policy')
        c = json.loads(p.read_text())
        if c.get('enabled') is False:
            if initialized: raise ValueError('Initialized cycle cannot be silently disabled')
            return None
        if c.get('enabled') is not True or c.get('version') != 1 or type(c.get('max_sources')) is not int or c['max_sources'] != 5 or c.get('upload_account') != ACCOUNT:
            raise ValueError('Invalid fixed five-source policy')
        return c
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise CycleBlocked('Acquisition cycle configuration requires reconciliation') from e


def _schema(db, identity):
    db.execute('CREATE TABLE acquisition_cycle_meta(version INTEGER NOT NULL, identity TEXT NOT NULL)')
    db.execute('INSERT INTO acquisition_cycle_meta VALUES(1,?)',(identity,))
    db.execute('CREATE TABLE acquisition_batches(id TEXT PRIMARY KEY,status TEXT NOT NULL,legacy INTEGER NOT NULL,account TEXT NOT NULL,created_at REAL NOT NULL,feedback TEXT)')
    db.execute('CREATE TABLE acquisition_members(stream TEXT NOT NULL,peak TEXT NOT NULL,batch_id TEXT NOT NULL,sha256 TEXT UNIQUE,path TEXT,manifest TEXT,PRIMARY KEY(stream,peak))')


def _initialize(db, root, cfg, *, first_activation=False):
    marker=Path(root)/'data/video_acquisition/cycle_identity.json'
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='acquisition_cycle_meta'").fetchone():
        rows=db.execute('SELECT version,identity FROM acquisition_cycle_meta').fetchall()
        if len(rows)!=1 or rows[0][0]!=1 or not marker.is_file() or marker.is_symlink() or json.loads(marker.read_text())!={'version':1,'identity':rows[0][1]}:
            raise CycleBlocked('Acquisition cycle ledger identity changed or marker missing')
        return
    if not first_activation or marker.exists():raise CycleBlocked('Acquisition cycle ledger missing; reconcile, never reset outstanding slots')
    identity=uuid.uuid4().hex
    _schema(db,identity)
    # A crash before commit leaves this marker and fails closed on the next attempt.
    atomic_json(marker,{'version':1,'identity':identity})
    # Existing canonical handoffs are drained, never re-submitted or regrouped.
    inbox = Path(root)/'data/temporal_pilot/inbox'
    observed = Path(root)/'data/temporal_pilot/discovery.sqlite3'
    historical = set()
    if observed.exists():
        with sqlite3.connect(observed.resolve().as_uri()+'?mode=ro', uri=True) as d:
            historical = {r[0] for r in d.execute('SELECT sha FROM observed WHERE historical=1')}
    members = []
    seen = set()
    for stream, peak, state, sha, path in db.execute('SELECT stream,peak,status,sha256,path FROM windows ORDER BY peak,stream'):
        if state=='deleted_by_user_after_clip_delivery': continue
        manifest = inbox/sha/'manifest.json' if sha else None
        if state=='complete':
            if sha in historical or sha and sha in seen: continue
            if sha:seen.add(sha)
        # Pending/unknown reservations survive activation, even without a source hash.
        members.append((stream, peak, sha, path, str(manifest) if manifest and manifest.is_file() else None))
    if members:
        key = 'CP-A5-legacy-'+uuid.uuid4().hex[:12]
        db.execute('INSERT INTO acquisition_batches VALUES(?,?,?,?,?,NULL)', (key,'waiting_feedback',1,cfg['upload_account'],time.time()))
        db.executemany('INSERT INTO acquisition_members VALUES(?,?,?,?,?,?)', [(s,p,key,h,f,m) for s,p,h,f,m in members])


def initialize(root):
    root = Path(root).resolve()
    with sqlite3.connect(root/'data/downloaded_windows.sqlite3',timeout=30) as db:
        db.execute('BEGIN IMMEDIATE')
        cfg = policy(root, db)
        if cfg: _initialize(db, root, cfg,first_activation=True)
    return status(root)


def admit(db, root, stream, peak):
    cfg = policy(root, db)
    if not cfg: return
    _initialize(db, root, cfg)
    rows = db.execute("SELECT id,status,legacy,account FROM acquisition_batches WHERE status!='complete'").fetchall()
    if len(rows)>1: raise CycleBlocked('Acquisition cycle has ambiguous active batches')
    if rows:
        key, state, legacy, account = rows[0]
        if account != cfg['upload_account'] or state != 'collecting' or legacy:
            raise CycleBlocked('Acquisition cycle waiting for clipping, Qianchuan upload and ZIP feedback: '+key)
    else:
        key = 'CP-A5-'+datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]
        db.execute('INSERT INTO acquisition_batches VALUES(?,?,?,?,?,NULL)',(key,'collecting',0,cfg['upload_account'],time.time()))
    count = db.execute('SELECT count(*) FROM acquisition_members WHERE batch_id=?',(key,)).fetchone()[0]
    if count>=5: raise CycleBlocked('Acquisition cycle five-source limit reached')
    db.execute('INSERT INTO acquisition_members(stream,peak,batch_id) VALUES(?,?,?)',(stream,peak,key))
    if count+1==5: db.execute("UPDATE acquisition_batches SET status='waiting_feedback' WHERE id=?",(key,))


def bind_source(db, root, stream, peak, sha, path):
    cfg = policy(root, db)
    if not cfg: return
    _initialize(db,root,cfg)
    row = db.execute('SELECT sha256,path FROM acquisition_members WHERE stream=? AND peak=?',(stream,peak)).fetchone()
    if row is None: raise CycleBlocked('Acquisition cycle source has no reserved slot')
    if row[0] is not None and row != (sha,str(path)):
        raise CycleBlocked('Acquisition cycle source identity changed')
    db.execute('UPDATE acquisition_members SET sha256=?,path=? WHERE stream=? AND peak=?',(sha,str(path),stream,peak))


def record_handoff(root, source, sha, manifest):
    root=Path(root).resolve();source=str(source);manifest=Path(manifest)
    dbpath=root/'data/downloaded_windows.sqlite3'
    with sqlite3.connect(dbpath,timeout=30) as db:
        db.execute('BEGIN IMMEDIATE')
        if not policy(root,db): return
        _initialize(db,root,policy(root,db))
        if manifest != root/'data/temporal_pilot/inbox'/sha/'manifest.json' or manifest.is_symlink():
            raise CycleBlocked('Noncanonical acquisition cycle handoff')
        value=json.loads(manifest.read_text())
        if value.get('source')!=source or value.get('source_sha256')!=sha:
            raise CycleBlocked('Acquisition cycle handoff identity differs')
        rows=db.execute('SELECT stream,peak,manifest FROM acquisition_members WHERE sha256=? AND path=?',(sha,source)).fetchall()
        # Historical baselines are not newly admitted work.
        if not rows: return
        if len(rows)!=1 or rows[0][2] not in (None,str(manifest)):
            raise CycleBlocked('Acquisition cycle handoff changed')
        db.execute('UPDATE acquisition_members SET manifest=? WHERE sha256=?',(str(manifest),sha))


def _members(db, key):
    names=('stream','peak','sha256','path','manifest')
    return [dict(zip(names,r)) for r in db.execute('SELECT stream,peak,sha256,path,manifest FROM acquisition_members WHERE batch_id=? ORDER BY peak,stream',(key,))]


def groups(root):
    root=Path(root).resolve();p=root/'data/downloaded_windows.sqlite3'
    if not p.exists(): return []
    with sqlite3.connect(p,timeout=30) as db:
        if not policy(root,db): return []
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='acquisition_batches'").fetchone(): return []
        output=[]
        statepath=root/'data/clip_progress/state.json'
        existing=json.loads(statepath.read_text())['batches'] if statepath.exists() else []
        assigned={s['sha'] for b in existing for s in b['sources']}
        for key,legacy,state in db.execute("SELECT id,legacy,status FROM acquisition_batches WHERE status!='collecting' ORDER BY created_at"):
            members=_members(db,key)
            frozen=[b for b in existing if b['id']==key]
            if frozen and not legacy:
                value={'id':key,'sources':[{'sha':m['sha256'],'path':m['path']} for m in members]}
                if len(frozen)!=1 or frozen[0]['sources']!=value['sources']:raise ValueError('Frozen cycle membership changed')
                output.append(value);continue
            if state=='complete':continue
            if legacy:members=[m for m in members if not m['sha256'] or m['sha256'] not in assigned]
            if members and all(m['sha256'] and m['path'] and m['manifest'] for m in members):
                for member in members:
                    mp=Path(member['manifest'])
                    if mp!=root/'data/temporal_pilot/inbox'/member['sha256']/'manifest.json' or mp.is_symlink():raise ValueError('Cycle handoff path changed')
                    value=json.loads(mp.read_text())
                    if value.get('source')!=member['path'] or value.get('source_sha256')!=member['sha256']:raise ValueError('Cycle handoff identity changed')
                output.append({'id':key,'sources':[{'sha':m['sha256'],'path':m['path']} for m in members]})
        return output


def seal(root):
    root=Path(root).resolve()
    with sqlite3.connect(root/'data/downloaded_windows.sqlite3',timeout=30) as db:
        db.execute('BEGIN IMMEDIATE')
        if not policy(root,db): raise CycleBlocked('Acquisition cycle disabled')
        rows=db.execute("SELECT id FROM acquisition_batches WHERE status='collecting'").fetchall()
        if len(rows)!=1: raise CycleBlocked('No unique acquisition cycle tail batch')
        members=_members(db,rows[0][0])
        if not members or not all(m['manifest'] for m in members): raise CycleBlocked('Tail batch still acquiring sources')
        db.execute("UPDATE acquisition_batches SET status='waiting_feedback' WHERE id=?",rows[0])
    return status(root)


def status(root):
    root=Path(root).resolve();p=root/'data/downloaded_windows.sqlite3'
    if not p.exists(): return {'enabled':False,'batches':[]}
    with sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True) as db:
        cfg=policy(root,db)
        if not cfg: return {'enabled':False,'batches':[]}
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='acquisition_batches'").fetchone()
        if not exists:
            if (root/'data/video_acquisition/cycle_identity.json').exists():raise CycleBlocked('Initialized acquisition ledger missing; reconcile before downloads')
            return {'enabled':True,'status':'needs_initialization','batches':[]}
        _initialize(db,root,cfg)
        batches=[]
        for key,state,legacy,account,created,proof in db.execute('SELECT * FROM acquisition_batches ORDER BY created_at'):
            batches.append({'id':key,'status':state,'legacy':bool(legacy),'account':account,'members':_members(db,key),'feedback':json.loads(proof) if proof else None})
        active=[b for b in batches if b['status']!='complete']
        allowed=not active or len(active)==1 and active[0]['status']=='collecting' and len(active[0]['members'])<5
        return {'enabled':True,'max_sources':5,'can_acquire':allowed,'batches':batches}


def _refresh_locked(root):
    from .acquisition_feedback import source_feedback
    root=Path(root).resolve();before=status(root)
    if not before['enabled']: return before
    for batch in before['batches']:
        if batch['status']!='waiting_feedback': continue
        proofs=[source_feedback(root,m,batch['account']) for m in batch['members']]
        value={'checked_at':time.time(),'ready':bool(proofs) and all(p['ready'] is True for p in proofs),'sources':proofs}
        with sqlite3.connect(root/'data/downloaded_windows.sqlite3',timeout=30) as db:
            db.execute('BEGIN IMMEDIATE');policy(root,db)
            if _members(db,batch['id']) != batch['members']: raise CycleBlocked('Cycle membership changed during feedback')
            db.execute("UPDATE acquisition_batches SET status=?,feedback=? WHERE id=? AND status='waiting_feedback'",('complete' if value['ready'] else 'waiting_feedback',json.dumps(value),batch['id']))
    result=status(root)
    atomic_json(root/'data/video_acquisition/cycle_status.json',result)
    return result


def refresh(root):
    root=Path(root).resolve()
    if not status(root)['enabled']:return status(root)
    folder=root/'data/video_acquisition';folder.mkdir(parents=True,exist_ok=True)
    with (folder/'cycle_feedback.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _refresh_locked(root)


def feedback_tick(root):
    """A malformed cycle never blocks independent, already-authorized ZIP delivery."""
    try:return refresh(root)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,sqlite3.Error,CycleBlocked) as e:
        return {'status':'waiting_reconciliation','reason':str(e)}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=('initialize','status','refresh','seal'));p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);a=p.parse_args()
    try:
        print(json.dumps(globals()[a.action](a.root),ensure_ascii=False));return 0
    except (OSError,ValueError,sqlite3.Error,CycleBlocked) as e:
        print(json.dumps({'status':'blocked','reason':str(e)},ensure_ascii=False));return 2


if __name__=='__main__': raise SystemExit(main())
