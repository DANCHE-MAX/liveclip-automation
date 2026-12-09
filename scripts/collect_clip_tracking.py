#!/usr/bin/env python3
"""Read-only entry point for the Agent/Codex scheduled collector."""
import argparse
from datetime import date
import json
from pathlib import Path
import sys
import signal
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from liveclip.clip_tracking import TrackingStore
from liveclip.clip_tracking_collect import collect
from liveclip.clip_tracking_view import export


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument('--index-only',action='store_true')
    parser.add_argument('--max-seconds',type=int,default=240)
    parser.add_argument('--through-day',type=date.fromisoformat)
    args=parser.parse_args()
    started=time.monotonic()
    root=args.root.resolve();store=TrackingStore(root/'data/clip_tracking/ledger.sqlite3')
    from liveclip.clip_daily_report import accounts
    def timeout(signum,frame):raise TimeoutError('time_budget')
    previous=signal.signal(signal.SIGALRM,timeout)
    signal.setitimer(signal.ITIMER_REAL,max(.1,min(args.max_seconds,240)))
    try:
        store.sync(root)
        if args.index_only:result={'status':'indexed'}
        else:result=collect(store,None,[a for a,n in accounts(root)],day=args.through_day,max_seconds=max(0,min(args.max_seconds,240)-(time.monotonic()-started)))
    except TimeoutError:
        result=collect(store,None,[],day=args.through_day,max_seconds=0)
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,previous)
    view=export(store,root/'outputs/clip_tracking')
    print(json.dumps({'collection':result,'view':view},ensure_ascii=False))


if __name__=='__main__':main()
