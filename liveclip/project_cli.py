"""Unified, opt-in entry points. Status never creates queues or starts work."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COMMANDS = {
    'acquire': ['-m', 'liveclip.download_registry'],
    'handoff': ['-m', 'liveclip.temporal_pilot.discovery', 'handoff'],
    'detector': ['-m', 'liveclip.temporal_pilot.discovery'],
    'clip': ['-m', 'liveclip.temporal_pilot.cli'],
    'clip-service': ['scripts/temporal_pilot_service.py'],
    'deliver': ['-m', 'liveclip.batch_delivery'],
    'progress': ['-m', 'liveclip.clip_progress'],
    'material': ['scripts/material_worker.py'],
    'cycle': ['-m', 'liveclip.acquisition_cycle'],
    'cleanup': ['-m', 'liveclip.media_lifecycle'],
}


def json_status(path):
    if not path.is_file():
        return {'status': 'unconfigured'}
    try:
        value = json.loads(path.read_text())
        if not isinstance(value, dict):
            raise ValueError('Expected JSON object')
        return {'status': 'recorded', 'value': value}
    except (OSError, ValueError):
        return {'status': 'unknown', 'reason': 'Unreadable or malformed local state'}


def queue_status(path, table, column):
    if not path.is_file():
        return {'status': 'unconfigured'}
    try:
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2) as db:
            # The only callers below supply fixed table/column names.
            values = [r[0] for r in db.execute(f'SELECT {column} FROM {table}')]
        statuses = [json.loads(v)['status'] for v in values] if column == 'state' else values
        if any(not isinstance(s, str) for s in statuses):
            raise ValueError('Missing queue status')
        return {'status': 'recorded', 'counts': dict(Counter(statuses))}
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        return {'status': 'unknown', 'reason': 'Unreadable or malformed local queue'}


def local_status(root):
    root = Path(root).expanduser().resolve()
    return {
        'root': str(root), 'read_only': True,
        'control': json_status(root / 'outputs/control_state.json'),
        'acquisition': queue_status(root / 'data/downloaded_windows.sqlite3', 'windows', 'status'),
        'acquisition_cycle': json_status(root / 'data/video_acquisition/cycle_status.json'),
        'acquisition_backlog': json_status(root / 'data/video_acquisition/backlog_queue.json'),
        'clipping': queue_status(root / 'data/temporal_pilot/tasks.sqlite3', 'tasks', 'status'),
        'delivery': json_status(root / 'data/clip_progress/batch_delivery_status.json'),
        'material': queue_status(root / 'data/material_worker/queue.sqlite3', 'jobs', 'state'),
        'cleanup': json_status(root / 'data/media_lifecycle/last_sweep.json'),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description='Liveclip: acquisition, clipping, Feishu delivery and material promotion')
    commands = parser.add_subparsers(dest='command')
    status = commands.add_parser('status', help='Read local status only; no network, no worker starts')
    status.add_argument('--root', type=Path, default=PROJECT_ROOT)
    for name in COMMANDS:
        command = commands.add_parser(name, add_help=False, help='Explicitly delegate to existing ' + name + ' entry')
        command.add_argument('arguments', nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == 'status':
        print(json.dumps(local_status(args.root), ensure_ascii=False, indent=2))
        return 0
    forwarded = args.arguments
    if forwarded[:1] == ['--']:
        forwarded = forwarded[1:]
    return subprocess.call([sys.executable, *COMMANDS[args.command], *forwarded], cwd=PROJECT_ROOT)


if __name__ == '__main__':
    raise SystemExit(main())
