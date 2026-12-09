"""Resolve a saved hourly slot without guessing from delayed dispatch time."""
import argparse
from datetime import datetime,timedelta
import fcntl
import json
from pathlib import Path
import re
import shlex
import subprocess
from zoneinfo import ZoneInfo
from .clipping_sop import targets
from .doubao_audio import atomic_json

BJT=ZoneInfo('Asia/Shanghai')


def instant(text):
    value=datetime.fromisoformat(text.replace('Z','+00:00'))
    if value.tzinfo is None:raise ValueError('Timezone required')
    return value.astimezone(BJT)


def resolve_slot(path,checkin,run_id,claim=False):
    path=Path(path)
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,160}',run_id):raise ValueError('Safe unique run ID required')
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        state=json.loads(path.read_text());first=instant(state['first_slot_bjt']);slot=instant(state['next_slot_bjt'])
        claims=state['claims']
        if state.get('automation_id')!='automation-3' or not isinstance(claims,dict):raise ValueError('Unexpected automation checkpoint')
        targets(first.isoformat());targets(slot.isoformat())
        expected=[first+timedelta(hours=i) for i in range(len(claims))]
        actual=sorted(instant(x['planned_slot_bjt']) for x in claims.values())
        if actual!=expected or slot!=first+timedelta(hours=len(claims)):
            raise ValueError('Checkpoint claims/next slot mismatch; never skip or reset')
        if run_id in claims:return {**claims[run_id],'reused':True}
        checkin=instant(checkin)
        if checkin<slot:return {'status':'not_due','next_slot_bjt':slot.isoformat(),'first_slot_bjt':first.isoformat()}
        result={'status':'claimed' if claim else 'due','run_id':run_id,'checkin_bjt':checkin.isoformat(),
                **targets(slot.isoformat()),'basis':'persisted_hourly_checkpoint',
                'later_due_slot_count':int((checkin-slot).total_seconds()//3600)}
        if claim:
            state['claims'][run_id]=result;state['next_slot_bjt']=(slot+timedelta(hours=1)).isoformat()
            atomic_json(path,state)
        return result


def validate_acquisition_command(command,run_id):
    """Match the downloader role, including repeated/reordered resource options."""
    tokens=shlex.split(command)
    try:index=tokens.index('liveclip.workflow_locks')
    except ValueError:raise ValueError('PID is not a workflow lock process') from None
    if index<1 or tokens[index-1]!='-m':raise ValueError('PID is not a workflow lock module')
    args=tokens[index+1:]
    if '--check-control' in args:raise ValueError('Control check does not hold a role lock')
    def values(option):
        found=[]
        for i,token in enumerate(args):
            if token==option:
                if i+1>=len(args) or args[i+1].startswith('--'):raise ValueError('Missing lock argument')
                found.append(args[i+1])
            elif token.startswith(option+'='):found.append(token.split('=',1)[1])
        return found
    resources=set(values('--resource'))
    if values('--owner')!=[run_id] or 'acquisition' not in resources or not resources.issubset({'acquisition','desktop'}):
        raise ValueError('PID must belong to this run acquisition lock; clipping is not a download role')


def validate_acquisition_holder(root,pid,run_id):
    if not pid or pid<=0:raise ValueError('Live acquisition role lock PID required for claim')
    proc=subprocess.run(['ps','-p',str(pid),'-o','command='],capture_output=True,text=True,check=True,timeout=5)
    validate_acquisition_command(proc.stdout,run_id)
    path=Path(root).resolve()/'outputs/workflow_locks/acquisition.lock'
    if path.is_symlink() or not path.is_file():raise ValueError('Project acquisition lock is missing')
    opened=subprocess.run(['lsof','-a','-p',str(pid),'-Fn','--',str(path)],capture_output=True,text=True,timeout=5)
    fields=opened.stdout.splitlines()
    if opened.returncode or 'p'+str(pid) not in fields or 'n'+str(path) not in fields:
        raise ValueError('PID does not hold this project acquisition lock file')
    with path.open('rb') as probe:
        try:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        fcntl.flock(probe,fcntl.LOCK_UN)
    raise ValueError('Project acquisition lock is not held')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state',type=Path,default=Path(__file__).resolve().parents[1]/'outputs/clipping_schedule/state.json')
    parser.add_argument('--checkin',required=True);parser.add_argument('--run-id',required=True)
    parser.add_argument('--claim',action='store_true');parser.add_argument('--lock-pid',type=int)
    args=parser.parse_args()
    try:
        from .workflow_locks import check_control
        check_control(Path(__file__).resolve().parents[1])
        if instant(args.checkin)>datetime.now(BJT)+timedelta(seconds=5):raise ValueError('Future check-in cannot authorize early execution')
        if args.claim:
            validate_acquisition_holder(Path(__file__).resolve().parents[1],args.lock_pid,args.run_id)
        print(json.dumps(resolve_slot(args.state,args.checkin,args.run_id,args.claim),ensure_ascii=False));return 0
    except BlockingIOError:
        print(json.dumps({'status':'busy'}));return 3
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.SubprocessError) as error:
        print(json.dumps({'status':'failed','error':str(error)},ensure_ascii=False));return 2


if __name__=='__main__':raise SystemExit(main())
