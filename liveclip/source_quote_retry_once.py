"""One explicitly authorized text-only review; unknown outcomes never resubmit."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from .doubao_audio import atomic_json
from .source_quote_positions import fingerprint, bound_request, extract, save_derived

VERSION = 'authorized_source_quote_review_once_v1'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def auth_path(folder, role):
    return Path(folder) / (role + '_source_positions_retry_once.json')


def authorize(folder, reference, actual, role, authorization, parent_nodes=()):
    from .sentence_production import verify_call
    if role not in ('audit', 'critic') or not isinstance(authorization, str) or not authorization.strip():
        raise ValueError('Explicit one-review authorization missing')
    folder = Path(folder)
    target = 'audit_enums' if role == 'audit' else 'independent_text_review_v2'
    node = role + '_source_positions_v2_03'
    parents = []
    for prior in parent_nodes:
        if prior not in [f'{role}_source_positions_v2_{n:02d}' for n in (1, 2)]:
            raise ValueError('Unexpected prior review node')
        verify_call(folder, prior)
        parents.append({'node': prior, 'request_sha256': digest(folder / (prior + '_input.json')),
                        'response_sha256': digest(folder / (prior + '.json'))})
    value = {'version': VERSION, 'role': role, 'node': node,
             'reference_sha256': fingerprint(reference), 'actual_sha256': fingerprint(actual),
             'max_model_requests': 1, 'authorization': authorization, 'parents': parents}
    path = auth_path(folder, role)
    if path.exists():
        if json.loads(path.read_text()) != value:
            raise ValueError('One-review authorization differs')
        return path
    if any((folder / (target + suffix)).exists() for suffix in ('.json', '_derived.json')):
        raise ValueError('Finished review cannot receive a new one-shot request')
    if (folder / (node + '_input.json')).exists() or (folder / (node + '.json')).exists():
        raise ValueError('Unexpected prior one-shot request; reconcile first')
    atomic_json(path, value)
    return path


def verify_authorization(folder, reference, actual, role, meta=None):
    from .sentence_production import verify_call
    folder = Path(folder)
    path = auth_path(folder, role)
    if not path.is_file():
        raise ValueError('One-review authorization missing')
    auth = json.loads(path.read_text())
    expected = {'version': VERSION, 'role': role, 'node': role + '_source_positions_v2_03',
                'reference_sha256': fingerprint(reference), 'actual_sha256': fingerprint(actual),
                'max_model_requests': 1}
    if any(auth.get(k) != v for k, v in expected.items()) or not auth.get('authorization'):
        raise ValueError('One-review source/role/limit binding changed')
    for prior in auth['parents']:
        node = prior['node']
        if node not in [f'{role}_source_positions_v2_{n:02d}' for n in (1, 2)]:
            raise ValueError('Prior review authorization scope changed')
        verify_call(folder, node)
        if (digest(folder / (node + '_input.json')) != prior['request_sha256'] or
                digest(folder / (node + '.json')) != prior['response_sha256']):
            raise ValueError('Prior complete review receipt changed')
    if meta is not None and (meta.get('node') != auth['node'] or meta.get('explicit_retry') != {
            'receipt': path.name, 'sha256': digest(path)}):
        raise ValueError('One-review provenance changed')
    return auth


def execute(folder, reference, actual, role, check, seed):
    from .evidence_text_review import derive
    from .sentence_production import verify_call
    folder = Path(folder)
    auth = verify_authorization(folder, reference, actual, role)
    target = 'audit_enums' if role == 'audit' else 'independent_text_review_v2'
    meta_path = folder / (target + '_derived.json')
    if meta_path.exists() and (folder / (target + '.json')).exists():
        verify_authorization(folder, reference, actual, role, json.loads(meta_path.read_text()))
        return verify_call(folder, target)
    node = auth['node']
    intent = folder / (role + '_source_positions_retry_once_execution.json')
    if intent.exists():
        saved = json.loads(intent.read_text())
        if (saved.get('node') != node or saved.get('authorization_sha256') != digest(auth_path(folder, role)) or
                saved.get('max_model_requests') != 1):
            raise ValueError('One-shot request intent binding changed')
        bound_request(folder, node, reference, actual, role, None)
        # Only a complete response can be reconciled after an interruption.
        # A saved intent, timeout, HTTP error or missing reply cannot spend again.
        try:
            raw = verify_call(folder, node)
        except (OSError, ValueError, KeyError) as error:
            raise ValueError('One-shot review already attempted; reconciliation only') from error
    else:
        check()
        prompt, schema = bound_request(folder, node, reference, actual, role, None)
        atomic_json(intent, {'node': node, 'authorization_sha256': digest(auth_path(folder, role)),
                             'status': 'request_intent', 'max_model_requests': 1,
                             'at': datetime.now(timezone.utc).isoformat()})
        raw = seed(folder, node, prompt, schema, check)
    canonical, receipt = extract(reference, actual, raw)
    derive(reference, actual, canonical)
    return save_derived(folder, reference, actual, role, node, raw,
                        explicit_retry={'receipt': auth_path(folder, role).name,
                                        'sha256': digest(auth_path(folder, role))})
