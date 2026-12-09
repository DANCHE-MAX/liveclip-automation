"""Verify existing source, upload and cloud-ZIP receipts. No network or writes."""
import hashlib
import json
import re
import sqlite3
import zipfile
from pathlib import Path
from .api_delivery_receipt import verify_message
from .large_cloud_delivery import verify_group_access
from .temporal_pilot.gates import read


def digest(path, algorithm='sha256'):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f,algorithm).hexdigest()


def rows(path, sql):
    if not Path(path).is_file(): return []
    with sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=10) as db:
        db.row_factory=sqlite3.Row
        return [dict(r) for r in db.execute(sql)]


def _clipping(root, member):
    from .clip_progress import summarize
    from .temporal_pilot.contracts import identity,MODEL
    from .clipping_sop import require_phase_gate
    sha=member['sha256']
    mp=Path(member['manifest'])
    if mp != root/'data/temporal_pilot/inbox'/sha/'manifest.json': raise ValueError('Clipping handoff path differs')
    manifest=read(mp)
    if manifest.get('source_sha256')!=sha or manifest.get('source')!=member['path']: raise ValueError('Clipping source identity differs')
    candidates=[]
    for task in rows(root/'data/temporal_pilot/tasks.sqlite3','SELECT * FROM tasks'):
        job=json.loads(task['job'])
        if job.get('source_sha256')==sha: candidates.append((task,job))
    if len(candidates)!=1: raise ValueError('Clipping task missing or ambiguous')
    task,job=candidates[0]
    if job.get('source')!=member['path'] or job.get('id')!=task['id']: raise ValueError('Clipping task source changed')
    if job.get('model')!=MODEL or job['id']!=identity(sha,MODEL):raise ValueError('Clipping task identity differs')
    if task['status'] not in ('complete','no_qualifying_clips'): raise ValueError('Clipping not terminal: '+task['status'])
    output=Path(job['output'])
    if output!=root/'data/temporal_pilot/jobs'/job['id'] or output.resolve()!=output or any(p.is_symlink() for p in (output,*output.parents)): raise ValueError('Clipping output outside canonical task root')
    sop=root/'data/temporal_pilot/inbox'/sha/'steps.json'
    if job.get('sop_state')!=str(sop):raise ValueError('Clipping SOP identity differs')
    require_phase_gate(sop,'review',sha)
    detail=json.loads(task['detail'])
    processor=job.get('processor')
    if processor in ('doubao_product_v1','speech_sentence_pause_v2'):
        selection=read(output/'product_v1/selection.json')
        if selection.get('source_sha256')!=sha or selection.get('version')!=processor:raise ValueError('Clipping selection source/processor differs')
        if detail.get('step')!='verify_semantic':
            review=read(output/'product_v1/review_result.json')
            results=[read(p) for p in sorted((output/'product_v1').glob('candidate_*/result.json'))]
            if review.get('source_sha256')!=sha or review.get('processor')!=processor or sorted(review['processed'],key=lambda r:r['id'])!=sorted(results,key=lambda r:r['id']) or review['accepted']!=[r for r in review['processed'] if r['status']=='accepted'] or any(r.get('source_sha256')!=sha for r in results):raise ValueError('Clipping terminal review differs')
    result=summarize(job,task['status'])
    for name in ('initial','accepted','rejected','pending','exported'):
        if type(result.get(name)) is not int or result[name]<0: raise ValueError('Clipping counts incomplete')
    if result['pending'] or result['accepted']!=result['exported']: raise ValueError('Clipping export incomplete')
    if job.get('processor') in ('doubao_product_v1','speech_sentence_pause_v2'):
        p=output/'product_v1/delivery_manifest.json'
        # No output has no delivery manifest; summarize has already checked every rejection.
        clips=[] if result['exported']==0 else read(p)['clips']
        if result['exported'] and read(p).get('source_sha256')!=sha: raise ValueError('Export source changed')
    else:
        base=output/'quality_v1' if job.get('processor')=='audio_grounded_v1' else output
        report=read(base/'review_report.json')
        clips=report['accepted']
    hashes=[c['sha256'] for c in clips]
    if len(hashes)!=result['exported'] or len(set(hashes))!=len(hashes) or any(not re.fullmatch('[a-f0-9]{64}',h) for h in hashes): raise ValueError('Clipping identities incomplete')
    if not hashes:
        if task['status']!='no_qualifying_clips' or detail.get('status')!='no_qualifying_clips':raise ValueError('Zero output lacks explicit terminal result')
        if processor in ('doubao_product_v1','speech_sentence_pause_v2'):
            if detail.get('step') not in ('verify_semantic','verify_review'):raise ValueError('Zero output lacks verified terminal stage')
        elif report.get('status') not in ('no_qualifying_clips','quality_baseline') or detail.get('step') not in ('semantic','review','verify_review'):raise ValueError('Zero output report is not terminal')
    return job,hashes


def _uploads(root, hashes, account):
    jobs=[json.loads(r['state']) for r in rows(root/'data/material_worker/queue.sqlite3','SELECT state FROM jobs')]
    proof=[]
    for sha in hashes:
        found=[j for j in jobs if j.get('account')==account and j.get('sha256')==sha]
        if len(found)!=1: raise ValueError('Upload proof missing or ambiguous: '+sha[:16])
        j=found[0];r=j.get('upload_readback',{})
        if not j.get('video_id') or r.get('id')!=j['video_id'] or not r.get('material_id') or not r.get('request_id') or r.get('signature')!=j.get('md5'):
            raise ValueError('Upload video/MD5 readback incomplete: '+sha[:16])
        path=Path(j['path'])
        if not path.is_relative_to(root) or any(p.is_symlink() for p in (path,*path.parents)) or digest(path)!=sha or digest(path,'md5')!=j['md5']:
            raise ValueError('Upload spool fingerprint changed: '+sha[:16])
        proof.append({'clip_sha256':sha,'account':account,'video_id':j['video_id'],'material_id':str(r['material_id']),'request_id':r['request_id']})
    return proof


def _package_inventory(root, folder, journal, package):
    retained=journal/'retained_zip_inventory.json'
    if retained.exists():
        value=read(retained)
        if value.get('package_sha256')!=package['sha256']: raise ValueError('ZIP retained inventory changed')
        return value['manifest']
    candidates=[Path(package['path'])]
    key=hashlib.sha256(package['path'].encode()).hexdigest()
    move=root/'data/media_lifecycle/moves'/(key+'.json')
    if move.exists():
        item=read(move)
        if item.get('source')!=package['path'] or item.get('sha256')!=package['sha256'] or item.get('status') not in ('moved','deleted'):raise ValueError('ZIP move evidence incomplete')
        if item['status']=='deleted':
            provenance=read(root/'data/media_lifecycle/packages'/(key+'.json'))
            items=provenance['items']
            if item.get('owner')!=str(folder) or provenance.get('owner')!=str(folder) or provenance.get('archive')!=package['path'] or provenance.get('delivered') is not True or not any(x.get('kind')=='ZIP' and x.get('path')==package['path'] and x.get('sha256')==package['sha256'] for x in items):raise ValueError('ZIP deleted provenance differs')
            originals={x['sha256'] for x in items if x['kind']=='原片'}
            if originals!={package['source_sha256']}:raise ValueError('ZIP deleted source differs')
            return {'source_sha256':package['source_sha256'],'clips':[{'sha256':h} for h in sorted({x['sha256'] for x in items if x['kind']=='切片'})],'files':items}
        candidates.append(Path(item['destination']))
    for path in candidates:
        if not path.is_file(): continue
        if not path.is_relative_to(root) or any(p.is_symlink() for p in (path,*path.parents)) or digest(path)!=package['sha256']:
            raise ValueError('ZIP bytes differ from delivery identity')
        with zipfile.ZipFile(path) as z: return json.loads(z.read('交付清单.json'))
    raise ValueError('ZIP content inventory missing; reconcile retained archive')


def _zip(root, member, job, hashes):
    from .batch_delivery import require_finished
    cfg=read(root/'config/clip_progress.json')
    batches=[b for b in read(root/'data/clip_progress/state.json')['batches'] if any(s['sha']==member['sha256'] for s in b['sources'])]
    if len(batches)!=1: raise ValueError('ZIP batch missing or ambiguous')
    batch=batches[0];require_finished(root,batch)
    identities=[s['sha'] for s in batch['sources']]
    if len(identities)!=len(set(identities)) or [s['path'] for s in batch['sources'] if s['sha']==member['sha256']]!=[member['path']]:raise ValueError('ZIP batch source mapping differs')
    if not re.fullmatch('[A-Za-z0-9-]+',batch['id']): raise ValueError('ZIP batch path invalid')
    base=root/'data/clip_progress/batch_delivery'/batch['id']
    completion=read(base/'complete.json')
    if completion.get('status')!='complete' or type(completion.get('sources')) is not int or completion['sources']!=len(batch['sources']): raise ValueError('ZIP batch not complete')
    source_receipt=read(base/(member['sha256']+'.json'))
    if source_receipt.get('status')!='complete': raise ValueError('ZIP source not complete')
    if job.get('processor') in ('doubao_product_v1','speech_sentence_pause_v2'):
        folder=Path(job['output'])/'product_v1/delivery'
    else: folder=base/member['sha256']
    manifest=read(folder/'package_manifest.json');packages=manifest['packages']
    result=read(folder/'delivery_result.json')
    if manifest.get('source_sha256')!=member['sha256'] or not packages or result.get('status')!='complete' or len(result['packages'])!=len(packages) or len(source_receipt['proofs'])!=len(packages): raise ValueError('ZIP package set incomplete')
    delivered=[];messages=[]
    for i,package in enumerate(packages,1):
        if package.get('source_sha256')!=member['sha256'] or type(package.get('clip_count')) is not int or package['clip_count']<=0: raise ValueError('ZIP package source/count differs')
        journal=folder/f'cloud_{i:02d}';pin=read(journal/'delivery_identity.json')
        if pin['package']!=package or any(pin['config'].get(k)!=cfg.get(k) for k in ('chat_id','app_id')): raise ValueError('ZIP frozen recipient/package differs')
        token=read(journal/'finish.json')['file_token'];download=read(journal/'download_verification.json')
        if download.get('token')!=token or download.get('sha256')!=package['sha256'] or download.get('owner_bot_bytes_verified') is not True: raise ValueError('ZIP remote bytes unverified')
        access=read(journal/'permission_readback.json');verify_group_access(access['settings'],access['members'],cfg['chat_id'])
        metadata=read(journal/'metadata.json');matches=[m for m in metadata['metas'] if m.get('doc_token')==token and m.get('title')==Path(package['path']).name and m.get('url')]
        if len(matches)!=1: raise ValueError('ZIP remote metadata differs')
        intent=read(journal/'send_intent.json');sent=read(journal/'send.json')
        if intent.get('chat_id')!=cfg['chat_id'] or matches[0]['url'] not in intent['text'] or Path(package['path']).name not in intent['text']: raise ValueError('ZIP message does not identify this package')
        proof=verify_message({'ok':True,'data':read(journal/'message_readback.json')},sent['message_id'],cfg['chat_id'],cfg['app_id'],text=intent['text'])
        for saved in (result['packages'][i-1],source_receipt['proofs'][i-1]):
            if saved.get('message_id')!=proof['message_id'] or saved.get('remote_bytes_verified') is not True: raise ValueError('ZIP delivery receipt differs')
        inventory=_package_inventory(root,folder,journal,package)
        contents=[c['sha256'] for c in inventory['clips']]
        if inventory.get('source_sha256')!=member['sha256'] or len(contents)!=package['clip_count'] or len(contents)!=len(set(contents)): raise ValueError('ZIP contents differ')
        files={f['sha256'] for f in inventory['files']}
        if not {member['sha256'],*contents}<=files:raise ValueError('ZIP source/clip media inventory incomplete')
        delivered.extend(contents);messages.append({'message_id':proof['message_id'],'package_sha256':package['sha256'],'file_token':token})
    if set(delivered)!=set(hashes) or len(delivered)!=len(hashes): raise ValueError('ZIP does not cover exact exported clip set')
    return messages


def source_feedback(root, member, account):
    root=Path(root).resolve();result={'source_sha256':member.get('sha256'),'ready':False}
    try:
        if not member.get('sha256') or not member.get('manifest') or not member.get('path'): raise ValueError('Source download/handoff incomplete')
        job,hashes=_clipping(root,member)
        result['clipping']='complete';result['clip_count']=len(hashes)
        if not hashes:
            return result|{'ready':True,'upload':'not_required_no_qualifying_clips','zip':'not_required_no_qualifying_clips'}
        result['upload']=_uploads(root,hashes,account)
        result['zip']=_zip(root,member,job,hashes)
        return result|{'ready':True}
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,IndexError,AttributeError,sqlite3.Error,zipfile.BadZipFile) as e:
        # Explain the local gate, never return raw network payloads or signed URLs.
        result['reason']=str(e)[:300] if isinstance(e,ValueError) else 'Feedback evidence missing or malformed: '+type(e).__name__
        if 'zip' not in result and result.get('upload'): result['reason']='ZIP: '+result['reason']
        return result
