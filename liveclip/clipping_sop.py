"""Local SOP evidence gate: no browser, model, upload, send, or deletion."""
import argparse
from datetime import datetime, timezone, timedelta
import fcntl
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo
from .doubao_audio import atomic_json

VERSION = 'clipping_sop_v2_20261202'
NAMES = ['schedule','control_and_locks','gap_reconciliation','hour_and_peaks',
         'source_acquisition','source_identity','semantic_admission',
         'exact_audio_visual_review','export_verification','platform_and_folder']
REQUIRED_CHECKS={
 1:['schedule_verified','target_verified'],2:['control_allowed','role_lock_alive'],
 3:['logs_reconciled','dedup_checked','quota_checked'],4:['coverage_complete','all_800_peaks_verified'],
 5:['window_verified','reservation_verified','download_result_known'],6:['source_identity_verified','source_hash_registered'],
 7:['semantic_complete_verified','semantic_quotes_verified'],8:['audio_review_verified','visual_review_verified','boundary_verified'],
 9:['export_verified','daily_limit_verified'],10:['library_both_confirmed','tags_and_plans_confirmed','archive_verified']}


class StepFailed(RuntimeError):
    pass


def digest(path):
    with Path(path).open('rb') as handle:
        return hashlib.file_digest(handle,'sha256').hexdigest()


class StepJournal:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)

    def record(self,step,checks,artifacts):
        with self.path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            state=json.loads(self.path.read_text()) if self.path.exists() else {'version':VERSION,'status':'running','steps':[]}
            if state.get('status')=='failed':raise StepFailed('Earlier step failed; reconcile evidence before a new run')
            proofs=[]
            for value in artifacts:
                p=Path(value)
                try:
                    if p.is_symlink() or not p.is_file() or not p.stat().st_size:raise ValueError('Evidence missing, empty, or symlink')
                    proofs.append({'path':str(p.resolve()),'sha256':digest(p)})
                except (OSError,ValueError) as error:
                    proofs.append({'path':str(p.absolute()),'error':str(error)})
            try:
                if type(step) is not int or not 1<=step<=10 or step!=len(state['steps'])+1:
                    raise ValueError('Steps must pass consecutively, without skipping')
                for row in state['steps']:
                    for proof in row['artifacts']:
                        p=Path(proof['path'])
                        if p.is_symlink() or not p.is_file() or digest(p)!=proof['sha256']:
                            raise ValueError('Earlier evidence missing or changed')
                if not isinstance(checks,dict) or not checks or any(x is not True for x in checks.values()):
                    raise ValueError('Every observed check must be true')
                if not set(REQUIRED_CHECKS[step]).issubset(checks):raise ValueError('Required checks missing for this SOP step')
                if not artifacts:raise ValueError('Actual evidence files required')
                if any('error' in p for p in proofs):raise ValueError('Actual evidence missing or invalid')
                state['steps'].append({'step':step,'name':NAMES[step-1],'checks':checks,'artifacts':proofs,'verified_at':datetime.now(timezone.utc).isoformat()})
                state['status']='complete' if step==10 else 'running'
                atomic_json(self.path,state)
                return state
            except (OSError,ValueError,TypeError) as error:
                state.update(status='failed',failed_step=step,error=str(error),failed_checks=checks,failed_artifacts=proofs,failed_at=datetime.now(timezone.utc).isoformat())
                atomic_json(self.path,state)
                raise StepFailed(f'SOP step {step} failed: {error}') from error


def targets(planned_slot):
    t=datetime.fromisoformat(planned_slot.replace('Z','+00:00'))
    if t.tzinfo is None:raise ValueError('Planned slot timezone required')
    t=t.astimezone(ZoneInfo('Asia/Shanghai'))
    if t.minute or t.second or t.microsecond:raise ValueError('Exact planned hourly slot required')
    return {'planned_slot_bjt':t.isoformat(),'target_start':(t-timedelta(hours=3)).isoformat(),'target_end':(t-timedelta(hours=2)).isoformat()}


def require_phase_gate(path,phase,source_sha):
    required={'semantic':6,'review':7,'export':8}[phase]
    if path is None:raise RuntimeError('SOP journal required before phase '+phase)
    state=json.loads(Path(path).read_text())
    if state.get('status')=='failed' or len(state.get('steps',[]))<required:raise RuntimeError('Previous SOP step has not passed')
    bound=[]
    for expected,row in enumerate(state['steps'][:required],1):
        if row.get('step')!=expected or not set(REQUIRED_CHECKS[expected]).issubset(row.get('checks',{})) or any(x is not True for x in row['checks'].values()):
            raise RuntimeError('Prior SOP checks incomplete')
        for proof in row['artifacts']:
            p=Path(proof['path'])
            if p.is_symlink() or not p.is_file() or digest(p)!=proof['sha256']:raise RuntimeError('Prior SOP evidence changed')
            if expected==required and p.suffix=='.json':
                data=json.loads(p.read_text())
                if isinstance(data,dict) and data.get('source_sha256')==source_sha:bound.append(data)
    if not bound:raise RuntimeError('Prior step evidence not bound to this source SHA')
    return bound


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state',type=Path)
    parser.add_argument('--step',type=int)
    parser.add_argument('--evidence',type=Path,help='Immutable JSON containing checks object and artifacts list')
    parser.add_argument('--planned-slot')
    args=parser.parse_args()
    try:
        if args.planned_slot:
            print(json.dumps(targets(args.planned_slot),ensure_ascii=False));return 0
        if not args.state or not args.step or not args.evidence:parser.error('state, step and evidence required')
        evidence=json.loads(args.evidence.read_text())
        state=StepJournal(args.state).record(args.step,evidence['checks'],evidence['artifacts'])
        print(json.dumps({'status':state['status'],'verified_step':args.step}));return 0
    except BlockingIOError:
        print(json.dumps({'status':'busy','step':args.step}));return 3
    except (StepFailed,OSError,ValueError,KeyError,TypeError) as error:
        # Malformed evidence is itself a durable step failure, never a pass.
        if args.state and args.step and not isinstance(error,StepFailed):
            try:StepJournal(args.state).record(args.step,{'evidence_parse_failed':False},[args.evidence] if args.evidence else [])
            except StepFailed:pass
            except BlockingIOError:
                print(json.dumps({'status':'busy','step':args.step}));return 3
        print(json.dumps({'status':'failed','step':args.step,'error':str(error)},ensure_ascii=False));return 2


if __name__=='__main__':raise SystemExit(main())
