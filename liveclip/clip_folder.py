"""Idempotent source + reviewed highlights folder; never moves/deletes inputs."""
import argparse
from datetime import datetime,timedelta
import fcntl
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
from zoneinfo import ZoneInfo
from .clipping_sop import digest
from .doubao_audio import atomic_json
from .paired_delivery import platform_snapshot,ACCOUNTS
from .post_upload import proof_valid


def archive_review(report_path,output_root,queue_path=None,post_path=None,exclusions=()):
    report_path=Path(report_path).resolve(strict=True);report=json.loads(report_path.read_text())
    if report.get('status')!='complete' or not report.get('accepted'):raise ValueError('Formal complete reviewed clips required')
    source=Path(report['source']);files=[(source,report['source_sha256'])]
    for i,c in enumerate(report['accepted'],1):
        if c['sha256'] in exclusions:raise ValueError('Manual exclusion cannot be archived or processed')
        if c.get('final_verification',{}).get('status')!='verified':raise ValueError('Final export comparison missing')
        files.append((Path(c.get('final_path') or report_path.parent/'clips'/f'clip_{i:02d}.mp4'),c['sha256']))
    if len({sha for _,sha in files})!=len(files):raise ValueError('Duplicate archive content')
    if len({p.name for p,_ in files})!=len(files):raise ValueError('Archive filename conflict')
    for p,sha in files:
        if p.is_symlink() or not p.is_file() or digest(p)!=sha:raise ValueError('Source/final content changed')
    match=re.search(r'(\d{4}-\d{2}-\d{2}) (\d{2})_(\d{2})-(\d{2})_(\d{2})\.mp4$',source.name)
    if not match:raise ValueError('Actual source date/window must be established from verified filename')
    date,h,m,eh,em=match.groups();start=datetime.fromisoformat(f'{date}T{h}:{m}:00').replace(tzinfo=ZoneInfo('Asia/Shanghai'))
    end=start.replace(hour=int(eh),minute=int(em))
    if end<=start:end+=timedelta(days=1)
    if (end-start).total_seconds()!=360:raise ValueError('Full six minute source filename required')
    batch=hashlib.sha256('\n'.join(sorted(sha for _,sha in files)).encode()).hexdigest()
    platform_status='platform_pending'
    if queue_path and post_path:
        receipts,ledger=platform_snapshot(queue_path,post_path)
        ready=[]
        for c in report['accepted']:
            videos={x['account']:x['video_id'] for x in receipts.get(c['sha256'],[]) if x['status']=='confirmed' and x['video_id']}
            ready.append(set(videos)==set(ACCOUNTS) and proof_valid(ledger.get('clips',{}).get(c['sha256'],{}),ACCOUNTS,c['sha256'],videos))
        if all(ready):platform_status='complete'
    output_root=Path(output_root);output_root.mkdir(parents=True,exist_ok=True)
    with (output_root/'.archive.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        label=start.strftime('%Y年%m月%d日%H:%M-')+end.strftime('%H:%M')
        if end.date()!=start.date():label=start.strftime('%Y年%m月%d日%H:%M-')+end.strftime('%Y年%m月%d日%H:%M')
        n=1
        while (destination:=output_root/f'{label}切片{n}号').exists():
            manifest=destination/'manifest.json'
            if destination.is_symlink() or not destination.is_dir() or not manifest.is_file():raise ValueError('Existing folder requires reconciliation')
            old=json.loads(manifest.read_text())
            if old.get('batch_id')==batch:
                expected=[{'name':p.name,'original_path':str(p.resolve()),'sha256':sha,'kind':'original' if i==0 else 'highlight'} for i,(p,sha) in enumerate(files)]
                if old.get('videos')!=expected or old.get('report_path')!=str(report_path) or old.get('report_sha256')!=digest(report_path):
                    raise ValueError('Archive manifest/report identity changed')
                members={p.name for p in destination.iterdir()}
                expected_names={p.name for p,_ in files}|{'manifest.json'}
                if 'platform_receipt.json' in members:expected_names.add('platform_receipt.json')
                if members!=expected_names or (destination/'platform_receipt.json').is_symlink():
                    raise ValueError('Unexpected archive video membership')
                for p,sha in files:
                    copy=destination/p.name
                    if copy.is_symlink() or not copy.is_file() or digest(copy)!=sha:raise ValueError('Archived content changed')
                atomic_json(destination/'platform_receipt.json',{'platform_status':platform_status,'batch_id':batch})
                return {'path':str(destination.resolve()),'status':platform_status,'batch_id':batch,'reused':True}
            n+=1
        staging=Path(tempfile.mkdtemp(prefix='.building-',dir=output_root))
        # Interrupted temporary folders are retained for audit/reconciliation;
        # they are never promoted until every copied video hash is verified.
        for p,sha in files:
            shutil.copy2(p,staging/p.name)
            if digest(staging/p.name)!=sha:raise ValueError('Copied video hash mismatch')
        atomic_json(staging/'manifest.json',{'batch_id':batch,'source_start_bjt':start.isoformat(),'source_end_bjt':end.isoformat(),
          'report_path':str(report_path),'report_sha256':digest(report_path),'platform_status':platform_status,
          'videos':[{'name':p.name,'original_path':str(p.resolve()),'sha256':sha,'kind':'original' if i==0 else 'highlight'} for i,(p,sha) in enumerate(files)]})
        staging.rename(destination)
        return {'path':str(destination.resolve()),'status':platform_status,'batch_id':batch,'reused':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('report',type=Path)
    parser.add_argument('--output-root',type=Path,default=Path(__file__).resolve().parents[1]/'data/剪辑归档')
    args=parser.parse_args();root=Path(__file__).resolve().parents[1]
    try:
        control=json.loads((root/'outputs/control_state.json').read_text())
        from .workflow_locks import check_control
        check_control(root)
        excluded=set()
        if control.get('post_upload_exclusions'):
            excluded={x['sha256'] for x in json.loads(Path(control['post_upload_exclusions']).read_text())['exclusions']}
        result=archive_review(args.report,args.output_root,root/'data/library_upload/queue.sqlite3',root/'data/post_upload/state.json',excluded)
        print(json.dumps(result,ensure_ascii=False));return 0 if result['status']=='complete' else 2
    except (OSError,ValueError,RuntimeError) as error:
        print(json.dumps({'status':'failed','error':str(error)},ensure_ascii=False));return 2


if __name__=='__main__':raise SystemExit(main())
