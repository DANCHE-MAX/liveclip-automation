"""Persistent business admission survives Temporal history retention."""
import json
import sqlite3
from pathlib import Path
from .gates import read


class Store:
    def __init__(self, root):
        self.root=Path(root); self.path=self.root/'data/temporal_pilot/tasks.sqlite3'
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,job TEXT NOT NULL,status TEXT NOT NULL,detail TEXT NOT NULL)')

    def db(self): return sqlite3.connect(self.path,timeout=30)

    def register(self, job):
        payload=json.dumps(job,sort_keys=True)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT job FROM tasks WHERE id=?',(job['id'],)).fetchone()
            if row and row[0]!=payload: raise ValueError('Existing business identity has different manifest')
            db.execute('INSERT OR IGNORE INTO tasks VALUES(?,?,?,?)',(job['id'],payload,'queued','{}'))

    def get(self, key):
        with self.db() as db: row=db.execute('SELECT job,status,detail FROM tasks WHERE id=?',(key,)).fetchone()
        if not row: raise ValueError('Task not admitted locally')
        return {'job':json.loads(row[0]),'status':row[1],'detail':json.loads(row[2])}

    def update(self, key, status, detail):
        with self.db() as db:
            prior=db.execute('SELECT status FROM tasks WHERE id=?',(key,)).fetchone()
            if prior and prior[0] in ('complete','no_qualifying_clips'):return
            changed=db.execute('UPDATE tasks SET status=?,detail=? WHERE id=?',(status,json.dumps(detail),key))
            if changed.rowcount!=1: raise ValueError('Task identity missing')
