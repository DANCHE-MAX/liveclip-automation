"""Prepare reviewed single batch ZIP deliveries locally, independently of Qianchuan work.

This module never sends, uploads, calls a model, or deletes source media.
"""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path

from .doubao_audio import atomic_json
from .paired_delivery import inspect_reviews,owned_clips

POLICY='reviewed_first_v1'


def _path(root,value):
    p=Path(value)
    return p if p.is_absolute() else root/p


def _reports(root,issues):
    reports=set()
    for state_path in sorted((root/'outputs/hourly_runs').glob('*/run_state.json')):
        try:
            state=json.loads(state_path.read_text())
            if not isinstance(state,dict): raise ValueError('Hourly state must be an object')
            refs=[]
            if state.get('review_report'): refs.append(state['review_report'])
            for key in ('review_reports','all_review_reports'):
                values=state.get(key,[])
                if not isinstance(values,list): raise ValueError('Review references must be a list')
                refs.extend(values)
            for ref in refs:
                if not isinstance(ref,str) or not ref: raise ValueError('Review reference must be a path')
                reports.add(_path(root,ref).resolve())
        except (OSError,ValueError,TypeError) as error:
            issues.append({'path':str(state_path),'error':str(error)})
    return sorted(reports)


def _excluded(root,control):
    value=control.get('post_upload_exclusions')
    path=_path(root,value) if value else root/'outputs/tag_plan_rollout_20261124/manual_15_exclusions.json'
    if not value and not path.exists(): return set()
    return {r['sha256'] for r in json.loads(path.read_text())['exclusions']}


def prepare(root):
    root=Path(root).resolve();output=root/'outputs/reviewed_delivery';output.mkdir(parents=True,exist_ok=True)
    with (output/'.prepare.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return _prepare(root,output)


def _prepare(root,output):
    issues=[];control_path=root/'outputs/control_state.json'
    control=json.loads(control_path.read_text()) if control_path.is_file() else {}
    held=control.get('workflow_hold') or control.get('status')=='paused_by_user'
    if control.get('manual_run_in_progress') and control.get('manual_run_lease_until'):
        held=held or datetime.fromisoformat(control['manual_run_lease_until'].replace('Z','+00:00'))>datetime.now(timezone.utc)
    if held: return {'status':'held','new_clip_count':0,'issues':[]}
    excluded=_excluded(root,control);owned=owned_clips(root/'outputs')
    registry=root/'data/downloaded_windows.sqlite3';queue=root/'data/library_upload/queue.sqlite3';post=root/'data/post_upload/state.json'
    selected=[];keys=set();hashes=set()
    for report_path in _reports(root,issues):
        try:
            report=json.loads(report_path.read_text())
            if not isinstance(report,dict): raise ValueError('Review must be an object')
            if report.get('status')!='complete': continue
            accepted=report.get('accepted',[])
            if not isinstance(accepted,list) or any(not isinstance(c,dict) or not isinstance(c.get('sha256'),str) for c in accepted):
                raise ValueError('Accepted clips require SHA256 records')
            wanted={c['sha256'] for c in accepted}-set(owned)-excluded-hashes
            if not wanted: continue
            current_keys={(str(r['stream']),str(r['peak'])) for r in report.get('source_registration',[])}
            clips,_=inspect_reviews([report_path],current_keys,registry,queue,post,POLICY,excluded,wanted)
            if clips:
                selected.append(report_path);keys.update(current_keys);hashes.update(clips)
        except (OSError,ValueError,KeyError,TypeError) as error:
            issues.append({'path':str(report_path),'error':str(error)})
    new_state=None;new_count=0
    from .single_delivery import build_single
    for report_path in selected:
        try:
            path,state=build_single(root,report_path,excluded)
            new_state=str(path);new_count+=len(state['clips'])
        except (OSError,ValueError,KeyError,TypeError) as error:
            issues.append({'path':str(report_path),'error':str(error)})
    batches=[]
    for path in sorted((output/'batches').glob('*/delivery_state.json')):
        state=json.loads(path.read_text())
        batches.append({'state_path':str(path.resolve()),'status':state['status'],
                        'clip_count':len(state['clips']),
                        'archives':{k:{f:v.get(f) for f in ('path','status','sha256','count')} for k,v in state['archives'].items()}})
    index={'policy':POLICY,'status':'ready' if any(b['status']=='ready' for b in batches) else 'no_new_ready_batch',
           'updated_at':datetime.now(timezone.utc).isoformat(),'new_state_path':new_state,
           'new_clip_count':new_count,'batches':batches,'issues':issues}
    from .delivery_recovery import plan
    index['delivery_actions'] = plan(root)
    atomic_json(output/'index.json',index)
    return index


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    args=parser.parse_args()
    try: result=prepare(args.root)
    except BlockingIOError: result={'status':'preparation_already_running','new_clip_count':0}
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__': main()
