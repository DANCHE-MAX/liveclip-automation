"""Two distinct archives and an explicit both-readback cleanup gate."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import sqlite3
import zipfile
from .doubao_audio import atomic_json
from .hourly_bundle import bundle_windows, digest
from .daily_bundle import media_probe
from .post_upload import VERSION, proof_valid

ACCOUNTS=['1799551556946955','1795124141125659']


def cleanup_ready(state):
    accounts=state.get('required_accounts',[])
    clips=state.get('clips',[])
    if len(accounts)!=2 or len(set(accounts))!=2 or not clips: return False
    if any(not c.get('sha256') or not set(accounts).issubset(c.get('confirmed_accounts',[])) for c in clips): return False
    requirement=state.get('post_upload_requirements')
    if requirement:
        if requirement!=VERSION: return False
        for clip in clips:
            videos={r.get('account'):r.get('video_id') for r in clip.get('upload_receipts',[]) if r.get('status')=='confirmed'}
            if not proof_valid(clip.get('post_upload',{}),accounts,clip['sha256'],videos): return False
    archives=state.get('archives',{})
    for kind in ('originals','highlights'):
        a=archives.get(kind,{})
        if a.get('status')!='sent' or not a.get('sha256'): return False
        proof=a.get('readback',{})
        if not proof.get('evidence_path') or any(proof.get(k) is not True for k in
            ('recipient_verified','filename_verified','upload_complete','no_failure_marker')): return False
    return True


@contextmanager
def delivery_lock(root):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    with (root/'.paired_delivery.lock').open('a') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX)
        try: yield
        finally: fcntl.flock(handle,fcntl.LOCK_UN)


def delivery_root(destination):
    destination=Path(destination).resolve()
    return next((p for p in destination.parents if p.name=='outputs'),destination.parent)


def owned_clips(root):
    """Any existing delivery owns its content, including uncertain or interrupted sends."""
    owned={}
    for path in Path(root).rglob('delivery_state.json'):
        state=json.loads(path.read_text())
        for item in state.get('clips',[])+state.get('source_files',[]):
            if isinstance(item,dict) and item.get('sha256'):
                owned.setdefault(item['sha256'],[]).append(str(path.resolve()))
    return owned


def platform_snapshot(queue_path,post_upload_path):
    ledger={'clips':{},'excluded':[]}
    if Path(post_upload_path).is_file():
        ledger=json.loads(Path(post_upload_path).read_text())
        if ledger.get('version')!=VERSION: raise ValueError('Unknown post-upload ledger')
    receipts={}
    if Path(queue_path).is_file():
        with sqlite3.connect('file:'+str(Path(queue_path).resolve())+'?mode=ro',uri=True) as db:
            for account,sha,status,video in db.execute('select account,sha256,status,video_id from tasks'):
                if account in ACCOUNTS:
                    receipts.setdefault(sha,[]).append({'account':account,'video_id':video,'status':status})
    return receipts,ledger


def refresh_platform_proof(state,queue_path,post_upload_path):
    """Refresh only platform proof; keep archive identities and delivery receipts intact."""
    receipts,ledger=platform_snapshot(queue_path,post_upload_path)
    for clip in state.get('clips',[]):
        sha=clip['sha256'];current=receipts.get(sha,[])
        clip['upload_receipts']=current
        clip['confirmed_accounts']=[r['account'] for r in current if r['status']=='confirmed' and r['video_id']]
        clip['post_upload']=ledger.get('clips',{}).get(sha,{}) if sha not in ledger.get('excluded',[]) else {}
    state['platform_proof_refreshed_at']=datetime.now(timezone.utc).isoformat()
    return state


def inspect_reviews(reports,keys,registry_path,queue_path,post_upload_path,policy,excluded=(),include_hashes=None):
    if policy not in ('strict_post_upload_v1','reviewed_first_v1'): raise ValueError('Unknown delivery policy')
    if policy=='strict_post_upload_v1' and not Path(post_upload_path).is_file():
        raise ValueError('Verified post-upload ledger required before packaging')
    receipts,ledger=platform_snapshot(queue_path,post_upload_path)
    excluded=set(excluded)|set(ledger.get('excluded',[]))
    keys={(str(s),str(p)) for s,p in keys};registered=set();clips={}
    with sqlite3.connect('file:'+str(Path(registry_path).resolve(strict=True))+'?mode=ro',uri=True) as registry:
        for report_path in map(Path,reports):
            report=json.loads(report_path.read_text())
            if report.get('status')!='complete': raise ValueError('Review not complete')
            matched={(str(x['stream']),str(x['peak'])) for x in report.get('source_registration',[])}
            if not matched or not matched.issubset(keys): raise ValueError('Source registration does not match requested keys')
            for stream,peak in matched:
                row=registry.execute('select status,path,sha256 from windows where stream=? and peak=?',(stream,peak)).fetchone()
                if not row or row[0]!='complete' or row[2]!=report.get('source_sha256') or Path(row[1]).resolve()!=Path(report['source']).resolve():
                    raise ValueError('Report/source registry mismatch')
                if digest(Path(row[1]))!=row[2]: raise ValueError('Original source hash changed')
            registered.update(matched)
            for i,c in enumerate(report.get('accepted',[]),1):
                if include_hashes is not None and c.get('sha256') not in include_hashes: continue
                p=Path(c.get('final_path') or report_path.parent/'clips'/f'clip_{i:02d}.mp4').resolve(strict=True)
                sha=digest(p);info=media_probe(p)
                if c.get('sha256')!=sha: raise ValueError('Reviewed final clip hash changed')
                if sha in excluded: raise ValueError('Excluded clip cannot be delivered')
                if not info['audio'] or not info['video'] or not 0<info['duration']<=30: raise ValueError('Invalid final clip')
                current=receipts.get(sha,[])
                confirmed=[r['account'] for r in current if r['status']=='confirmed' and r['video_id']]
                proof=ledger.get('clips',{}).get(sha,{})
                videos={r['account']:r['video_id'] for r in current if r['status']=='confirmed' and r['video_id']}
                if policy=='strict_post_upload_v1':
                    if not set(ACCOUNTS).issubset(confirmed): raise ValueError('Both material libraries must confirm')
                    if not proof_valid(proof,ACCOUNTS,sha,videos): raise ValueError('Tag and running-plan post-upload confirmations required')
                clips[sha]={'source':str(p),'sha256':sha,'duration_seconds':info['duration'],
                            'confirmed_accounts':confirmed,'upload_receipts':current,
                            'source_report':str(report_path.resolve()),'post_upload':proof}
    return clips,registered


def build_pair(reports,keys,registry_path,queue_path,destination,post_upload_path=None,
               policy='strict_post_upload_v1',excluded=(),include_hashes=None):
    destination=Path(destination)
    with delivery_lock(delivery_root(destination)):
        return _build_pair(reports,keys,registry_path,queue_path,destination,post_upload_path,
                           policy,excluded,include_hashes)


def _build_pair(reports,keys,registry_path,queue_path,destination,post_upload_path,policy,excluded,include_hashes):
    post_upload_path=Path(post_upload_path or Path(__file__).resolve().parents[1]/'data/post_upload/state.json')
    keys=sorted({(str(s),str(p)) for s,p in keys})
    clips,registered=inspect_reviews(reports,keys,registry_path,queue_path,post_upload_path,policy,excluded,include_hashes)
    if set(clips)&set(owned_clips(delivery_root(destination))): raise ValueError('Clip already owned by an existing delivery; reconcile instead of resending')
    if not clips: raise ValueError('No qualifying clips; never send empty archives')
    if registered!=set(keys): raise ValueError('Unmapped extra original window')
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=False)
    state={'status':'preparing','required_accounts':ACCOUNTS,'clips':list(clips.values()),
           'original_keys':[{'stream':s,'peak':p} for s,p in keys],'archives':{},
           'cleanup':{'status':'blocked_until_both_archives_sent_and_readback'},
           'format_version':'paired_zip_v1','delivery_policy':policy,'post_upload_requirements':VERSION,
           'post_upload_evidence_path':str(post_upload_path.resolve())}
    state_path=destination/'delivery_state.json';atomic_json(state_path,state)
    suffix='_'+destination.name if policy=='reviewed_first_v1' else ''
    original=bundle_windows(registry_path,keys,destination/('originals_6min'+suffix+'.zip'))
    state['archives']['originals']={**original,'status':'ready'};atomic_json(state_path,state)
    target=destination/('highlights'+suffix+'.zip');temporary=destination/'.highlights.zip.tmp'
    entries=[]
    with zipfile.ZipFile(temporary,'x',zipfile.ZIP_STORED) as z:
        for i,item in enumerate(clips.values(),1):
            entry={**item,'name':f'{i:02d}_{Path(item["source"]).name}'}
            z.write(item['source'],entry['name']);entries.append(entry)
        z.writestr('manifest.json',json.dumps({'count':len(entries),'clips':entries},ensure_ascii=False,indent=2))
    with zipfile.ZipFile(temporary) as z:
        if z.testzip() is not None: raise ValueError('ZIP integrity failed')
        for entry in entries:
            if hashlib.sha256(z.read(entry['name'])).hexdigest()!=entry['sha256']: raise ValueError('ZIP hash mismatch')
    temporary.replace(target)
    state['archives']['highlights']={'path':str(target.resolve()),'count':len(entries),'sha256':digest(target),'status':'ready'}
    state['status']='ready';atomic_json(state_path,state)
    return state
