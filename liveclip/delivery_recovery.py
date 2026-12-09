"""Local delivery decisions only. UI evidence must come from cua_repl.

No sending, model calls, uploads, cleanup, or automatic resetting of unknown states.
"""
import argparse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import json
from pathlib import Path

RECIPIENT = '邵鹏辉'


def recovery_action(archive, evidence):
    if archive.get('status') == 'sent':
        return 'skip_sent'
    if evidence.get('upload_in_progress') is True:
        return 'wait_upload'
    if archive.get('status') not in ('sending', 'uncertain'):
        return 'isolate'
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(evidence['checked_at'])).total_seconds()
        fresh = 0 <= age <= 120
    except (KeyError, TypeError, ValueError):
        fresh = False
    identity = (evidence.get('recipient') == RECIPIENT
                and evidence.get('filename') == Path(archive.get('path', '')).name
                and bool(archive.get('sha256'))
                and evidence.get('sha256') == archive.get('sha256'))
    fields = ('exact_chat_search_complete', 'file_absent', 'no_upload_in_progress',
              'confirmation_cancelled', 'normal_chat_restored')
    proof = evidence.get('evidence_path')
    attempts = archive.get('send_attempt_count')
    if (fresh and identity and isinstance(attempts, int) and attempts == 1
            and archive.get('recovery_attempt_count', 0) == 0
            and all(evidence.get(k) is True for k in fields)
            and isinstance(proof, str) and Path(proof).is_file()):
        return 'retry_once'
    return 'isolate'


def plan(root):
    root = Path(root)
    result = {'status': 'ready', 'send': [], 'api': [], 'reconcile': [], 'isolated': [], 'issues': [],
              'ui_precondition': 'No unresolved attachment modal or active upload; verify normal correct private chat before next batch'}
    control_path = root/'outputs/control_state.json'
    control = json.loads(control_path.read_text()) if control_path.exists() else {}
    held = control.get('workflow_hold') or control.get('status') == 'paused_by_user'
    if control.get('manual_run_in_progress') and control.get('manual_run_lease_until'):
        held = held or datetime.fromisoformat(control['manual_run_lease_until'].replace('Z', '+00:00')) > datetime.now(timezone.utc)
    if held:
        result['status'] = 'held'
        return result
    batch_details = {}
    for path in sorted((root/'outputs/reviewed_delivery/batches').glob('*/delivery_state.json')):
        try:
            state = json.loads(path.read_text())
            archives = state['archives']
            kinds = ('batch',) if state.get('format_version') == 'single_batch_zip_v1' else ('originals', 'highlights')
            if set(archives) != set(kinds): raise ValueError('Incomplete or unexpected archive structure')
            unresolved = any(archives[k].get('status') not in ('ready', 'sent') for k in kinds)
            peaks = sorted(datetime.fromisoformat(k['peak'].replace('Z', '+00:00')).astimezone(ZoneInfo('Asia/Shanghai')).isoformat() for k in state.get('original_keys', []))
            half_sent = len(kinds) == 2 and sum(archives[k].get('status') == 'sent' for k in kinds) == 1
            batch_details[str(path.resolve())] = {'clip_count': len(state.get('clips', [])), 'source_peaks_bjt': peaks}
            isolated = state.get('delivery_recovery', {}).get('isolated') is True
            for kind in kinds:
                archive = archives[kind]
                item = {'state_path': str(path.resolve()), 'archive': kind, 'status': archive.get('status'), 'half_sent': half_sent, 'source_peaks_bjt': peaks}
                if archive.get('status') == 'sent':
                    continue
                if archive.get('delivery_channel')=='lark_api':
                    result['api'].append(item)
                elif state.get('test_only'):
                    result['isolated'].append(item)
                elif isolated:
                    result['isolated'].append(item)
                elif archive.get('status') != 'ready':
                    result['reconcile'].append(item)
                elif not unresolved:
                    result['send'].append(item)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            result['issues'].append({'state_path': str(path), 'error': str(error)})
    result['send'].sort(key=lambda x: (not x['half_sent'], x['source_peaks_bjt'][0] if x['source_peaks_bjt'] else '9999', x['state_path'], x['archive'] != 'originals'))
    ordered = list(dict.fromkeys(x['state_path'] for x in result['send']))
    result['round'] = [x for x in result['send'] if x['state_path'] in ordered[:2]]
    result['next_cursor'] = result['send'][0] if result['send'] else None
    pending = set(x['state_path'] for group in ('send', 'api', 'reconcile', 'isolated') for x in result[group])
    result['summary'] = {'pending_batches': len(pending), 'pending_archives': sum(len(result[k]) for k in ('send', 'api', 'reconcile', 'isolated')), 'pending_clips': sum(batch_details[p]['clip_count'] for p in pending), 'source_peaks_bjt': sorted({v for p in pending for v in batch_details[p]['source_peaks_bjt']}), 'coverage_note': 'Peak times identify source batches, not continuous coverage or send times'}
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    p.add_argument('--state', type=Path)
    p.add_argument('--archive', choices=('originals', 'highlights', 'batch'))
    p.add_argument('--evidence', type=Path)
    args = p.parse_args()
    if any((args.state, args.archive, args.evidence)):
        if not all((args.state, args.archive, args.evidence)):
            p.error('--state, --archive, --evidence must be supplied together')
        result = {'action': recovery_action(json.loads(args.state.read_text())['archives'][args.archive],
                                             json.loads(args.evidence.read_text()))}
    else:
        result = plan(args.root)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
