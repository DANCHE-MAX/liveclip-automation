"""Atomic BJT daily export slots; unknown renders consume their reserved slots."""
from datetime import datetime
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

BJT = ZoneInfo('Asia/Shanghai')
LIMIT = 50


def day_of(value=None):
    t = datetime.fromisoformat(value.replace('Z', '+00:00')) if isinstance(value, str) else value
    t = t or datetime.now(BJT)
    if t.tzinfo is None:
        raise ValueError('Timezone required')
    return t.astimezone(BJT).date().isoformat()


class DailyClipLimit:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS reservations(day TEXT,run TEXT,count INTEGER NOT NULL,status TEXT NOT NULL,PRIMARY KEY(day,run))')
            db.execute('CREATE TABLE IF NOT EXISTS clips(sha TEXT PRIMARY KEY,day TEXT NOT NULL,run TEXT NOT NULL)')

    def db(self):
        return sqlite3.connect(self.path, timeout=30)

    def status(self,now=None):
        day=day_of(now)
        with self.db() as db:
            used=db.execute('SELECT COALESCE(SUM(count),0) FROM reservations WHERE day=?',(day,)).fetchone()[0]
        return {'day':day,'used':used,'remaining':max(0,LIMIT-used),'limit':LIMIT}

    def retarget(self,run,old_day,now=None):
        """Move an unpublished draft's slot, atomically, to its publication day."""
        day=day_of(now)
        if day==old_day:return self.reserve(run,1,now)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT count,status FROM reservations WHERE day=? AND run=?',(old_day,run)).fetchone()
            if not row or row[1]!='reserved':raise ValueError('Only an unpublished reserved draft can change day')
            old=db.execute('SELECT count,status FROM reservations WHERE day=? AND run=?',(day,run)).fetchone()
            if old:return {'day':day,'count':old[0],'status':old[1]}
            used=db.execute('SELECT COALESCE(SUM(count),0) FROM reservations WHERE day=?',(day,)).fetchone()[0]
            count=min(row[0],max(0,LIMIT-used))
            db.execute("UPDATE reservations SET count=0,status='complete' WHERE day=? AND run=?",(old_day,run))
            if count:db.execute('INSERT INTO reservations VALUES(?,?,?,?)',(day,run,count,'reserved'))
            return {'day':day,'count':count,'status':'reserved' if count else 'daily_limit_reached'}

    def reserve(self, run, count, now=None):
        if not run or type(count) is not int or not 1 <= count <= LIMIT:
            raise ValueError('Valid run and 1..50 requested slots required')
        day = day_of(now)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT count,status FROM reservations WHERE day=? AND run=?', (day, run)).fetchone()
            used = db.execute('SELECT COALESCE(SUM(count),0) FROM reservations WHERE day=?', (day,)).fetchone()[0]
            if row:
                return {'day':day, 'count':row[0], 'status':row[1], 'remaining':max(0,LIMIT-used)}
            allocated = min(count, max(0,LIMIT-used))
            if allocated:
                db.execute('INSERT INTO reservations VALUES(?,?,?,?)', (day,run,allocated,'reserved'))
            return {'day':day, 'count':allocated, 'status':'reserved' if allocated else 'daily_limit_reached', 'remaining':max(0,LIMIT-used-allocated)}

    def complete(self, run, day, hashes):
        if len(set(hashes)) != len(hashes) or any(not isinstance(s,str) or len(s)!=64 for s in hashes):
            raise ValueError('Distinct final SHA256 values required')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT count,status FROM reservations WHERE day=? AND run=?',(day,run)).fetchone()
            if not row or len(hashes)>row[0]:raise ValueError('No sufficient export reservation')
            old={x[0] for x in db.execute('SELECT sha FROM clips WHERE day=? AND run=?',(day,run))}
            if row[1]=='complete':
                if old!=set(hashes):raise ValueError('Completed export differs; reconcile')
                return
            for sha in hashes:
                found=db.execute('SELECT day,run FROM clips WHERE sha=?',(sha,)).fetchone()
                if found and found!=(day,run):raise ValueError('Final content already counted in another export')
                db.execute('INSERT OR IGNORE INTO clips VALUES(?,?,?)',(sha,day,run))
            db.execute("UPDATE reservations SET count=?,status='complete' WHERE day=? AND run=?",(len(hashes),day,run))

    def uncertain(self, run, day):
        with self.db() as db:
            db.execute("UPDATE reservations SET status='uncertain' WHERE day=? AND run=? AND status!='complete'",(day,run))

    def import_completed(self, reports):
        """Count existing successful exports before a new-policy first export.

        Prefer generated_at, then actual media mtime; for deleted files use the
        report's timestamp conservatively. No request or media regeneration.
        """
        import json
        for path in reports:
            report=json.loads(Path(path).read_text())
            if report.get('status')!='complete':continue
            for i,clip in enumerate(report.get('accepted',[]),1):
                sha=clip.get('sha256')
                if not sha:continue
                media=Path(clip.get('final_path') or Path(path).parent/'clips'/f'clip_{i:02d}.mp4')
                stamp=clip.get('generated_at') or report.get('completed_at')
                day=day_of(stamp) if stamp else day_of(datetime.fromtimestamp((media if media.exists() else Path(path)).stat().st_mtime,BJT))
                run='existing:'+sha
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if db.execute('SELECT 1 FROM clips WHERE sha=?',(sha,)).fetchone():continue
                    db.execute('INSERT INTO clips VALUES(?,?,?)',(sha,day,run))
                    db.execute('INSERT INTO reservations VALUES(?,?,?,?)',(day,run,1,'complete'))


def main():
    import argparse,json
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--now');args=parser.parse_args()
    root=Path(__file__).resolve().parents[1];q=DailyClipLimit(root/'data/daily_clip_exports.sqlite3')
    q.import_completed(p for p in (root/'outputs').rglob('review_report.json')
                       if day_of(datetime.fromtimestamp(p.stat().st_mtime,BJT))==day_of(args.now))
    print(json.dumps(q.status(args.now)));return 0


if __name__=='__main__':raise SystemExit(main())
