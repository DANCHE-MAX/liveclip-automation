"""One canonical paid run per source SHA and model, across output directories."""
from pathlib import Path
import sqlite3


def bind_source_run(path,sha,model,output,owner=None):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);output=str(Path(output).resolve())
    with sqlite3.connect(path,timeout=30) as db:
        db.execute('CREATE TABLE IF NOT EXISTS runs(sha TEXT,model TEXT,output TEXT,PRIMARY KEY(sha,model))')
        db.execute('BEGIN IMMEDIATE')
        _owners(db)
        held=db.execute('SELECT owner FROM owners WHERE sha=? AND model=?',(sha,model)).fetchone()
        if held and held[0]!=owner or owner and not held:raise RuntimeError('Source ownership conflict')
        row=db.execute('SELECT output FROM runs WHERE sha=? AND model=?',(sha,model)).fetchone()
        if row and row[0]!=output:raise RuntimeError('Source already owns a paid run; reuse/reconcile '+row[0])
        db.execute('INSERT OR IGNORE INTO runs VALUES(?,?,?)',(sha,model,output))



def _owners(db):
    db.execute('CREATE TABLE IF NOT EXISTS owners(sha TEXT,model TEXT,owner TEXT NOT NULL,output TEXT NOT NULL,PRIMARY KEY(sha,model))')


def assert_owner(path, sha, model, owner=None):
    """Legacy callers cannot advance a source claimed by the pilot."""
    if not Path(path).exists():
        if owner: raise RuntimeError('Source ownership missing')
        return
    with sqlite3.connect(path, timeout=30) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='owners'").fetchone():
            if owner: raise RuntimeError('Source ownership missing')
            return
        row = db.execute('SELECT owner FROM owners WHERE sha=? AND model=?', (sha,model)).fetchone()
        if row and row[0] != owner or owner and not row:
            raise RuntimeError('Source is owned by another controller; do not execute')


def claim_owner(path, sha, model, output, owner):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    output=str(Path(output).resolve())
    if not owner: raise ValueError('Owner required')
    with sqlite3.connect(path,timeout=30) as db:
        _owners(db)
        db.execute('CREATE TABLE IF NOT EXISTS runs(sha TEXT,model TEXT,output TEXT,PRIMARY KEY(sha,model))')
        db.execute('BEGIN IMMEDIATE')
        previous=db.execute('SELECT owner,output FROM owners WHERE sha=? AND model=?',(sha,model)).fetchone()
        if previous:
            if previous!=(owner,output): raise RuntimeError('Source owner/output conflict')
            return
        if db.execute('SELECT 1 FROM runs WHERE sha=? AND model=?',(sha,model)).fetchone():
            raise RuntimeError('Existing paid run is not eligible for pilot takeover')
        db.execute('INSERT INTO owners VALUES(?,?,?,?)',(sha,model,owner,output))
        db.execute('INSERT INTO runs VALUES(?,?,?)',(sha,model,output))
