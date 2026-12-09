"""Independent acquisition/clipping roles, with shared desktop and delivery locks.

No model, network, UI, receipt, or control-state mutations occur here.
"""
import argparse
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import sys


class WorkflowHeld(RuntimeError):
    pass


def check_control(root):
    path = Path(root)/'outputs/control_state.json'
    control = json.loads(path.read_text()) if path.exists() else {}
    if control.get('workflow_hold') or control.get('status') == 'paused_by_user':
        raise WorkflowHeld('workflow_hold or paused_by_user')
    if control.get('manual_run_in_progress'):
        value = control.get('manual_run_lease_until')
        try:
            until = datetime.fromisoformat(value.replace('Z', '+00:00'))
            active = until > datetime.now(timezone.utc)
        except (AttributeError, ValueError, TypeError):
            active = True
        if active:
            raise WorkflowHeld('legacy manual lease active or uncertain; do not override')


@contextmanager
def hold_resources(root, resources, owner, state=None):
    root = Path(root).resolve()
    resources = sorted(set(resources))
    if not resources or any(r not in {'acquisition', 'clipping', 'delivery', 'desktop'} for r in resources):
        raise ValueError('resources must be acquisition, clipping, delivery, or desktop')
    if not owner:
        raise ValueError('owner required')
    paths = [root/'outputs/workflow_locks'/f'{r}.lock' for r in resources]
    if state is not None:
        state = Path(state).resolve()
        # Reuse the existing batch sender lock; do not introduce a parallel namespace.
        if not state.is_relative_to(root/'outputs') or state.name != 'delivery_state.json' or not state.is_file():
            raise ValueError('state must be an existing delivery_state.json inside outputs')
        paths.append(state.parent/'.paired_delivery.lock')
    check_control(root)
    with ExitStack() as stack:
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = stack.enter_context(path.open('a+'))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Check again after acquisition so waiting/restarting never bypasses a hold.
        check_control(root)
        yield {'status': 'acquired', 'owner': owner, 'pid': os.getpid(),
               'resources': resources, 'state': str(state) if state else None,
               'acquired_at': datetime.now(timezone.utc).isoformat()}
        # Closing descriptors releases kernel locks, including on exceptions/process exit.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--owner')
    parser.add_argument('--resource', action='append', default=[])
    parser.add_argument('--state', type=Path)
    parser.add_argument('--check-control', action='store_true')
    args = parser.parse_args()
    try:
        if args.check_control:
            check_control(args.root)
            print(json.dumps({'status': 'allowed'}), flush=True)
            return 0
        with hold_resources(args.root, args.resource, args.owner, args.state) as receipt:
            print(json.dumps(receipt), flush=True)
            # Keep this process alive during the associated action. Newline or EOF releases.
            sys.stdin.readline()
        print(json.dumps({'status': 'released'}), flush=True)
        return 0
    except BlockingIOError:
        print(json.dumps({'status': 'busy'}), flush=True)
        return 3
    except (WorkflowHeld, ValueError, OSError) as exc:
        print(json.dumps({'status': 'held', 'reason': str(exc)}), flush=True)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
