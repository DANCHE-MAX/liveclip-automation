"""Validated clipping-folder handoff to one ZIP; never sends or deletes media."""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import zipfile
from .daily_bundle import media_probe
from .hourly_bundle import digest
from .doubao_audio import atomic_json
from .paired_delivery import ACCOUNTS, VERSION, delivery_lock, owned_clips, inspect_reviews


def build_single(root, report_path, excluded=()):
    root=Path(root).resolve();report_path=Path(report_path).resolve()
    report=json.loads(report_path.read_text())
    manifests=[]
    for p in (root/'data/剪辑归档').glob('*/manifest.json'):
        m=json.loads(p.read_text())
        if Path(m['report_path']).resolve()==report_path:manifests.append((p,m))
    if len(manifests)!=1:raise ValueError('Exactly one published clipping folder required')
    mp,manifest=manifests[0];folder=mp.parent
    if folder.is_symlink() or mp.is_symlink():raise ValueError('Symlink handoff rejected')
    if manifest['report_sha256']!=digest(report_path):raise ValueError('Archive report changed')
    source=Path(report['source'])
    if source.is_symlink() or not source.is_file():raise ValueError('Unsafe source')
    match=re.search(r'(\d{4}-\d{2}-\d{2}) (\d{2})_(\d{2})-(\d{2})_(\d{2})\.mp4$',source.name)
    if not match:raise ValueError('Verified source time required')
    date,h,m,eh,em=match.groups()
    start=datetime.fromisoformat(f'{date}T{h}:{m}:00').replace(tzinfo=ZoneInfo('Asia/Shanghai'))
    end=start.replace(hour=int(eh),minute=int(em))
    if end<=start:end+=timedelta(days=1)
    if (end-start).total_seconds()!=360 or manifest['source_start_bjt']!=start.isoformat() or manifest['source_end_bjt']!=end.isoformat():raise ValueError('Source time mismatch')
    label=start.strftime('%Y年%m月%d日%H:%M-')+end.strftime('%H:%M' if start.date()==end.date() else '%Y年%m月%d日%H:%M')
    if not re.fullmatch(re.escape(label)+r'切片[1-9]\d*号',folder.name):raise ValueError('Batch folder naming mismatch')
    expected=[{'name':Path(report['source']).name,'original_path':str(Path(report['source']).resolve()),'sha256':report['source_sha256'],'kind':'original'}]
    for i,c in enumerate(report['accepted'],1):
        if c.get('final_verification',{}).get('status')!='verified':raise ValueError('Final verification missing')
        p=Path(c.get('final_path') or report_path.parent/'clips'/f'clip_{i:02d}.mp4')
        if p.is_symlink() or not p.is_file():raise ValueError('Unsafe highlight')
        p=p.resolve()
        expected.append({'name':p.name,'original_path':str(p),'sha256':c['sha256'],'kind':'highlight'})
    if manifest['videos']!=expected:raise ValueError('Manifest/report mapping mismatch')
    if len({v['sha256'] for v in expected})!=len(expected):raise ValueError('Duplicate media')
    names={v['name'] for v in expected}|{'manifest.json'}
    if (folder/'platform_receipt.json').exists():names.add('platform_receipt.json')
    if {p.name for p in folder.iterdir()}!=names:raise ValueError('Unexpected archive members')
    hashes={}
    for name in names:
        p=folder/name
        if p.is_symlink() or not p.is_file():raise ValueError('Unsafe archive member')
        hashes[name]=digest(p)
    for v in expected:
        if hashes[v['name']]!=v['sha256']:raise ValueError('Archived content changed')
    source_info=media_probe(Path(report['source']))
    if not source_info['audio'] or not source_info['video'] or not 358<=source_info['duration']<=365:
        raise ValueError('Full source audio/video duration invalid')
    keys={(str(x['stream']),str(x['peak'])) for x in report['source_registration']}
    post=root/'data/post_upload/state.json'
    clips,registered=inspect_reviews([report_path],keys,root/'data/downloaded_windows.sqlite3',root/'data/library_upload/queue.sqlite3',post,'reviewed_first_v1',excluded)
    if not clips or registered!=keys:raise ValueError('No fully mapped reviewed clips')
    batch=hashlib.sha256('\n'.join(sorted(v['sha256'] for v in expected)).encode()).hexdigest()
    if manifest['batch_id']!=batch:raise ValueError('Batch identity mismatch')
    with delivery_lock(root/'outputs'):
        if set(clips)&set(owned_clips(root/'outputs')):raise ValueError('Clip already owned; reconcile existing delivery')
        dest=root/'outputs/reviewed_delivery/batches'/batch[:24];dest.mkdir(parents=True,exist_ok=False)
        state={'format_version':'single_batch_zip_v1','batch_id':batch,'status':'preparing','delivery_policy':'reviewed_first_v1','required_accounts':ACCOUNTS,'post_upload_requirements':VERSION,'clips':list(clips.values()),'original_keys':[{'stream':s,'peak':p} for s,p in sorted(keys)],'archives':{},'source_folder':str(folder),'source_start_bjt':manifest['source_start_bjt'],'source_end_bjt':manifest['source_end_bjt'],'cleanup':{'status':'cleanup_pending','sender_cleanup_authorized':False}}
        sp=dest/'delivery_state.json';atomic_json(sp,state)
        temp=dest/'.batch.zip.tmp';target=dest/(folder.name+'.zip')
        with zipfile.ZipFile(temp,'x',zipfile.ZIP_STORED,allowZip64=True) as z:
            for name in sorted(names):z.write(folder/name,folder.name+'/'+name)
        with zipfile.ZipFile(temp) as z:
            if z.testzip() is not None:raise ValueError('ZIP corrupt')
            for name,sha in hashes.items():
                h=hashlib.sha256()
                with z.open(folder.name+'/'+name) as f:
                    for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
                if h.hexdigest()!=sha:raise ValueError('ZIP member changed')
        os.link(temp,target);temp.unlink()
        state['archives']['batch']={'path':str(target),'sha256':digest(target),'size_bytes':target.stat().st_size,'count':len(expected),'clip_count':len(clips),'status':'ready','send_attempt_count':0}
        state['status']='ready';atomic_json(sp,state)
        return sp,state


def record_event(root, state_path, event, evidence):
    """Persist observed UI evidence; this function never clicks or sends."""
    import fcntl
    from datetime import datetime, timezone
    from .workflow_locks import check_control
    from .delivery_recovery import plan
    root=Path(root).resolve();state_path=Path(state_path).resolve(strict=True)
    if not state_path.is_relative_to(root/'outputs/reviewed_delivery/batches'):
        raise ValueError('State outside delivery queue')
    check_control(root)
    with (state_path.parent/'.paired_delivery.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        state=json.loads(state_path.read_text())
        if state.get('format_version')!='single_batch_zip_v1':raise ValueError('Single batch state required')
        a=state['archives']['batch'];p=Path(a['path'])
        if p.is_symlink() or not p.is_file() or digest(p)!=a['sha256']:raise ValueError('ZIP changed')
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(evidence['checked_at'])).total_seconds()
        proof=Path(evidence['evidence_path'])
        if not 0<=age<=120 or not proof.is_file():raise ValueError('Fresh UI evidence required')
        if evidence.get('recipient')!='邵鹏辉' or evidence.get('personal_chat') is not True or evidence.get('filename')!=p.name or evidence.get('sha256')!=a['sha256']:
            raise ValueError('Recipient or attachment mismatch')
        now=datetime.now(timezone.utc).isoformat()
        if state.get('test_only') or a.get('delivery_channel')=='lark_api':raise ValueError('API-owned batch must use API reconciliation')
        if event=='intent':
            if a['status']!='ready' or a.get('send_attempt_count',0) or a.get('send_intent_at'):raise ValueError('Existing intent requires reconciliation')
            if evidence.get('confirmation_verified') is not True:raise ValueError('Attachment confirmation required')
            a.update(status='sending',send_intent_at=now,send_attempt_count=1,confirmation_evidence=evidence)
            state['status']='sending'
        elif event=='sent':
            if a['status'] not in ('sending','uncertain'):raise ValueError('No pending send to reconcile')
            flags=('file_list_verified','recipient_verified','filename_verified','upload_complete','no_failure_marker')
            if any(evidence.get(k) is not True for k in flags) or evidence.get('sender')!='段超' or evidence.get('size_bytes')!=p.stat().st_size or not evidence.get('send_time'):
                raise ValueError('Independent exact file-list readback required')
            datetime.fromisoformat(evidence['send_time'])
            a.update(status='sent',sent_at=evidence['send_time'],readback={**evidence,'channel':'official_lark_client','recorded_at':now})
            state['status']='sent_cleanup_pending'
        else:raise ValueError('Unknown delivery event')
        atomic_json(state_path,state)
    atomic_json(root/'outputs/reviewed_delivery/resume_state.json',{'updated_at':now,'delivery_actions':plan(root)})
    return state


def main():
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument('--state',type=Path,required=True)
    p.add_argument('--event',choices=('intent','sent'),required=True)
    p.add_argument('--evidence',type=Path,required=True)
    a=p.parse_args()
    print(json.dumps(record_event(a.root,a.state,a.event,json.loads(a.evidence.read_text())),ensure_ascii=False))

if __name__=='__main__':main()
