"""Explicit, cache-only rederivation of source-bound evidence under recovery rules."""
import json
from pathlib import Path
from .clipping_sop import digest
from .doubao_audio import atomic_json
from .source_quote_positions import compact_payload, payload, extract, save_derived
from .candidate_policy import RECOVERY, RECOVERY_V6, derive


def source(folder, reference, actual, role, node):
    from .sentence_production import verify_call
    folder=Path(folder)
    if node not in [f'{role}_source_positions_v2_{n:02d}' for n in (1,2)]:
        raise ValueError('Unexpected original evidence node')
    inp=json.loads((folder/(node+'_input.json')).read_text())
    bound=json.loads(inp['prompt'].split('\nSOURCE_POSITIONS_JSON\n',1)[1])
    if bound not in (payload(reference,actual,role),compact_payload(reference,actual,role)):
        raise ValueError('Original replay text or role differs')
    raw=verify_call(folder,node)
    return raw,inp


def verify(folder, reference, actual, role, meta):
    folder=Path(folder);pointer=meta['replayed_evidence'];p=folder/pointer['receipt']
    if digest(p)!=pointer['sha256']:raise ValueError('Evidence replay authorization changed')
    saved=json.loads(p.read_text());identity=json.loads((folder.parent/'recovery_identity.json').read_text())
    if (saved.get('version')!='cache_evidence_recovery_v1' or saved.get('role')!=role
        or saved.get('video_sha256')!=identity['video_sha256'] or not saved.get('authorization')
        or saved.get('policy') not in (RECOVERY,RECOVERY_V6)
        or saved.get('policy')!=json.loads((folder/(role+'_candidate_policy.json')).read_text())['version']):raise ValueError('Evidence recovery identity differs')
    original=Path(saved['source']);node=saved['node']
    if meta.get('node')!=node or digest(original/(node+'_input.json'))!=saved['input_sha256'] or digest(original/(node+'.json'))!=saved['response_sha256']:
        raise ValueError('Original evidence receipt changed')
    return source(original,reference,actual,role,node)


def replay(original, folder, reference, actual, role, node, video_sha256, authorization):
    from .sentence_production import verify_call
    original=Path(original).resolve();folder=Path(folder)
    if not authorization:raise ValueError('Recovery authorization required')
    raw,_=source(original,reference,actual,role,node)
    policy=json.loads((folder/(role+'_candidate_policy.json')).read_text())['version']
    if policy not in (RECOVERY,RECOVERY_V6):raise ValueError('Unexpected recovery profile')
    canonical,_=extract(reference,actual,raw);derive(reference,actual,canonical,policy=policy)
    value={'version':'cache_evidence_recovery_v1','role':role,'source':str(original),'node':node,
           'video_sha256':video_sha256,'policy':policy,'authorization':authorization,
           'input_sha256':digest(original/(node+'_input.json')),'response_sha256':digest(original/(node+'.json'))}
    p=folder/(role+'_evidence_replay.json')
    if p.exists() and json.loads(p.read_text())!=value:raise ValueError('Frozen evidence replay differs')
    atomic_json(p,value)
    result=save_derived(folder,reference,actual,role,node,raw,
                        replayed_evidence={'receipt':p.name,'sha256':digest(p)})
    return verify_call(folder,'audit_enums' if role=='audit' else 'independent_text_review_v2')
