"""Small JSON contracts. No Temporal or media dependencies."""
import hashlib
import re
from pathlib import Path

MODEL = 'doubao-seed-2-0-mini-260428'
REVISION = 7
QUEUE = 'liveclip-pilot-v1'
STEPS = ('admit', 'semantic', 'verify_semantic', 'review', 'verify_review', 'export', 'register')


def identity(sha, model):
    if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha) or not model:
        raise ValueError('Valid SHA256 and model required')
    return 'clip-pilot-' + hashlib.sha256((sha+':'+model).encode()).hexdigest()


def local_file(value, root):
    p = Path(value)
    if not p.is_absolute() or not p.is_relative_to(root):
        raise ValueError('File must be inside project with absolute path')
    if any(x.is_symlink() for x in (p, *p.parents)) or not p.is_file():
        raise ValueError('Missing file or symlink')
    resolved=p.resolve()
    if not resolved.is_relative_to(Path(root).resolve()):raise ValueError('Path escapes project')
    return resolved


def parse_job(value, root):
    root = Path(root).resolve()
    required = {'source', 'source_sha256', 'sop_state', 'model', 'pipeline_revision'}
    if not isinstance(value, dict) or not required.issubset(value):
        raise ValueError('Incomplete explicit source manifest')
    if value['model'] != MODEL or value['pipeline_revision'] != REVISION:
        raise ValueError('Model/pipeline version requires reconciliation')
    processor=value.get('processor')
    if processor not in (None,'audio_grounded_v1','doubao_product_v1','speech_sentence_pause_v2'):raise ValueError('Unknown processor')
    key = identity(value['source_sha256'], value['model'])
    return {**{k:value[k] for k in required},
            **({'processor':processor} if processor else {}),
            'source': str(local_file(value['source'], root)),
            'sop_state': str(local_file(value['sop_state'], root)),
            'root': str(root), 'id': key,
            'registry': str(root/'data/downloaded_windows.sqlite3'),
            'output': str(root/'data/temporal_pilot/jobs'/key), 'policy': 1}
