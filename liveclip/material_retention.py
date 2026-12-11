"""Positive same-ID retention proofs for the fixed material-worker destination."""
import re
import json
import hashlib
from pathlib import Path
from liveclip.post_upload import OfficialAdapter, Blocked, now


def load_origins(path, expected_sha256):
    path = Path(path)
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha256:
        raise Blocked('Frozen origin index changed')
    index = json.loads(path.read_text())
    scope = ('1795124141125659', '1797385644951627')
    if (index.get('account'), index.get('plan')) != scope:
        raise Blocked('Frozen origin index scope mismatch')
    candidates = {}
    for pin in index['pages']:
        source = Path(pin['path'])
        if not source.is_absolute() or source.is_symlink() or hashlib.sha256(source.read_bytes()).hexdigest() != pin['sha256']:
            raise Blocked('Frozen official origin changed')
        page = json.loads(source.read_text()); params = page.get('params', {})
        if page.get('code') != 0 or not page.get('request_id') or (str(params.get('advertiser_id')), str(params.get('ad_id'))) != scope:
            raise Blocked('Official origin scope/evidence invalid')
        for row in page['rows']:
            video = row.get('video') or {}; old = video.get('video_id'); mid = str(video.get('material_id', ''))
            if row.get('material_select_type') != 'CUSTOM' or row.get('material_status') not in ('DELIVERY_OK', 'DELIVERY_NOT', 'EXCLUDE') or row.get('is_delete') is True or not old or not re.fullmatch('[1-9][0-9]*', mid):
                continue
            candidates.setdefault(old, []).append({'material_id': mid, 'origin_receipt': str(source), 'origin_sha256': pin['sha256']})
    return {old: rows[0] for old, rows in candidates.items() if len({x['material_id'] for x in rows}) == 1}


class ExactRetentionAdapter(OfficialAdapter):
    def __init__(self, token, origins):
        super().__init__(token)
        self.origins = origins

    def reconcile_detail(self, account, plan, detail, expected):
        if (str(account), str(plan)) != ('1795124141125659', '1797385644951627'):
            raise Blocked('Exact retention origin scope mismatch')
        result = {**detail, 'ids': list(detail['ids'])}
        evidence = list(detail.get('exact_retained_evidence', []))
        for old in sorted(set(expected)-set(result['ids'])):
            origin = self.origins.get(old)
            if origin is None:
                continue
            mid = str(origin.get('material_id', ''))
            if not re.fullmatch('[1-9][0-9]*', mid) or not origin.get('origin_receipt') or not re.fullmatch('[a-f0-9]{64}', origin.get('origin_sha256', '')):
                raise Blocked('Exact retention origin malformed')
            raw = self._request('/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/', {
                'advertiser_id': account, 'ad_id': plan,
                'filtering': {'material_type': 'VIDEO', 'material_select_type': 'CUSTOM',
                              'material_status': 'ALL', 'search_keyword': mid},
                'page': 1, 'page_size': 100})
            data = raw['data']; info = data.get('page_info') or {}; rows = data.get('ad_material_infos')
            if not isinstance(rows, list) or info.get('page') != 1 or info.get('total_page') != 1 or info.get('total_number') != len(rows) or not raw.get('request_id'):
                raise Blocked('Exact retention membership coverage unknown')
            matches = [row for row in rows if str(((row.get('material_info') or {}).get('video_material') or {}).get('material_id')) == mid]
            if len(matches) != 1:
                raise Blocked('Exact retention identity ambiguous')
            row = matches[0]; video = (row.get('material_info') or {}).get('video_material') or {}
            if row.get('material_select_type') != 'CUSTOM' or row.get('material_status') not in ('DELIVERY_OK', 'DELIVERY_NOT', 'EXCLUDE') or row.get('is_delete') is True:
                raise Blocked('Original exact plan member not retained')
            if video.get('video_id') != old:
                # Different IDs still require the existing material+MD5 alias proof.
                continue
            result['ids'].append(old)
            evidence.append({'video_id': old, 'material_id': mid,
                             'request_id': raw['request_id'], 'checked_at': now(),
                             'material_status': row['material_status'],
                             'origin_receipt': origin['origin_receipt'],
                             'origin_sha256': origin['origin_sha256']})
        result['exact_retained_evidence'] = evidence
        return super().reconcile_detail(account, plan, result, expected)


def create_adapter(root, token):
    """Use pinned positive official origins; unknown identity keeps strict checks."""
    from .material_worker import config
    cfg = config(root)
    origin = cfg.get('retention_origins')
    if origin is None:
        return OfficialAdapter(token)
    return ExactRetentionAdapter(token, load_origins(origin['path'], origin['sha256']))
