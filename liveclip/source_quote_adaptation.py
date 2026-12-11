"""Explicit cache-only adaptation of unfinished legacy evidence selections."""
import hashlib
import json
from pathlib import Path

from .doubao_audio import atomic_json
from .sentence_pause import fact_units, normalize
from .source_quote_positions import VERSION, fingerprint, units, save_derived


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def marker(folder, role):
    return Path(folder) / (role + '_source_positions_adaptation.json')


def source(folder, reference, actual, role, node, verify_node):
    if node not in [f'{role}_evidence_v1_{n:02d}' for n in (1, 2)]:
        raise ValueError('Not a matching legacy evidence node')
    folder = Path(folder)
    inp = json.loads((folder / (node + '_input.json')).read_text())
    bound = json.loads(inp['prompt'].split('\nEVIDENCE_BINDING_JSON\n', 1)[1])
    if bound != {'reference': reference, 'actual': actual, 'fact_units': fact_units(actual), 'role': role}:
        raise ValueError('Legacy text and unit bindings differ')
    raw = verify_node(folder, node)
    identity = {'version': VERSION, 'role': role, 'node': node,
                'reference_sha256': fingerprint(reference), 'actual_sha256': fingerprint(actual),
                'request_sha256': digest(folder / (node + '_input.json')),
                'response_sha256': digest(folder / (node + '.json')),
                'model_response_sha256': fingerprint(raw)}
    return raw, identity


def convert(reference, actual, raw):
    if not isinstance(raw, dict) or set(raw) != {'facts', 'issues', 'comparison'}:
        raise ValueError('Legacy evidence shape differs')
    lookup = {u['id']: u['text'] for u in units(actual)}
    value = {'facts': [], 'issues': [], 'comparison': {}}
    for kind, fields in [('facts', {'category', 'evidence_ids', 'quote'}),
                         ('issues', {'kind', 'evidence_ids', 'quote', 'reason', 'missing_part'})]:
        if not isinstance(raw[kind], list):
            raise ValueError('Legacy evidence arrays missing')
        for item in raw[kind]:
            if not isinstance(item, dict) or set(item) != fields or not isinstance(item['quote'], str):
                raise ValueError('Legacy evidence shape differs')
            ids = item['evidence_ids']
            if not isinstance(ids, list) or not ids or len(set(ids)) != len(ids) or any(i not in lookup for i in ids):
                raise ValueError('Legacy evidence IDs invalid')
            spans = []
            for i in ids:
                quote = item['quote']
                start = lookup[i].find(quote) if quote else -1
                # Preserve an exact narrow selection when available; otherwise use
                # the saved unit IDs. Never rewrite or concatenate the model quote.
                spans.append({'unit_id': i, 'start': start if start >= 0 else None,
                              'end': start + len(quote) if start >= 0 else None})
            value[kind].append({**{k: v for k, v in item.items() if k not in ('evidence_ids', 'quote')},
                                'spans': spans})
    comparison = raw['comparison']
    if not isinstance(comparison, dict) or set(comparison) != {
            'relation', 'reference_quote', 'actual_quote', 'reason'}:
        raise ValueError('Legacy comparison shape differs')
    value['comparison'] = {'relation': comparison['relation'], 'reason': comparison['reason']}
    for origin, text, unit_id in [('reference', reference, 'REFERENCE'), ('actual', actual, 'ACTUAL')]:
        quote = comparison[origin + '_quote']
        if not isinstance(quote, str):
            raise ValueError('Legacy comparison quote is not text')
        if normalize(reference) == normalize(actual):
            # Legacy derive already decides identical normalized ASR without
            # relying on the model's comparison quotations. Bind both complete
            # frozen texts; keep relation/reason and their contradiction checks.
            span = {'unit_id': unit_id, 'start': None, 'end': None}
        elif quote:
            if text.count(quote) != 1:
                raise ValueError('Legacy comparison range is missing or ambiguous')
            start = text.index(quote)
            span = {'unit_id': unit_id, 'start': start, 'end': start + len(quote)}
        else:
            span = None
        value['comparison'][origin + '_span'] = span
    return value


def authorize(folder, reference, actual, role, node, authorization, verify_node):
    if not isinstance(authorization, str) or not authorization.strip():
        raise ValueError('Explicit source-position adaptation authorization missing')
    folder = Path(folder)
    raw, identity = source(folder, reference, actual, role, node, verify_node)
    from .source_quote_positions import extract
    from .evidence_text_review import derive
    canonical, receipt = extract(reference, actual, convert(reference, actual, raw))
    derive(reference, actual, canonical)
    expected = {**identity, 'authorization': authorization,
                'adapted_positions_sha256': fingerprint(convert(reference, actual, raw))}
    path = marker(folder, role)
    if path.exists():
        if json.loads(path.read_text()) != expected:
            raise ValueError('Legacy adaptation authorization changed')
        return path
    target = 'audit_enums' if role == 'audit' else 'independent_text_review_v2'
    if any((folder / (target + suffix)).exists() for suffix in ('.json', '_derived.json')):
        raise ValueError('Finished legacy verdict must remain unchanged')
    atomic_json(path, expected)
    return path


def verify(folder, reference, actual, role, verify_node, meta=None):
    path = marker(folder, role)
    saved = json.loads(path.read_text())
    raw, identity = source(folder, reference, actual, role, saved['node'], verify_node)
    if (any(saved.get(k) != v for k, v in identity.items()) or not saved.get('authorization') or
            saved.get('adapted_positions_sha256') != fingerprint(convert(reference, actual, raw))):
        raise ValueError('Legacy adaptation receipt or source changed')
    if meta is not None and (meta.get('node') != saved['node'] or meta.get('legacy_adaptation') != {
            'receipt': path.name, 'sha256': digest(path)}):
        raise ValueError('Legacy adaptation provenance changed')
    return convert(reference, actual, raw)


def run(folder, reference, actual, role, check):
    from .sentence_production import verify_call
    check()
    path = marker(folder, role)
    raw = verify(folder, reference, actual, role, verify_call)
    node = json.loads(path.read_text())['node']
    return save_derived(Path(folder), reference, actual, role, node, raw,
                        migration={'receipt': path.name, 'sha256': digest(path)})
