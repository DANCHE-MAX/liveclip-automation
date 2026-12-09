"""Local-only managed media lifecycle. Audit records live outside the deletion area."""
import argparse, fcntl, hashlib, json, os, re, shutil
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .large_cloud_delivery import sha256, read
from .doubao_audio import atomic_json
from .workflow_locks import hold_resources, check_control


def enabled(root):
    p=Path(root)/'config/media_lifecycle.json'
    return p.exists() and read(p).get('enabled') is True


def layout(root):
    root=Path(root).resolve();base=root/'自动化切片'
    for name in ('原片','切片','待发送ZIP','已发送'):
        p=base/name
        if any(x.is_symlink() for x in [p,*p.parents]):raise ValueError('Symlink in media root')
        p.mkdir(parents=True,exist_ok=True)
    (root/'data/media_lifecycle/packages').mkdir(parents=True,exist_ok=True)
    (root/'data/media_lifecycle/moves').mkdir(parents=True,exist_ok=True)
    return base


@contextmanager
def locked(root):
    layout(root)
    with (Path(root)/'data/media_lifecycle/lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


def ident(value):return hashlib.sha256(str(value).encode()).hexdigest()


def window_prefix(path):
    name=Path(path).stem
    match=re.search(r'(\d{4})年(\d{2})月(\d{2})日-\d{2}:\d{2}-(?:(?:\d{4}年\d{2}月\d{2}日-)?\d{2}:\d{2})',name)
    if match:return match.group(0)
    match=re.search(r'(\d{4})-(\d{2})-(\d{2}) (\d{2})_(\d{2})-(\d{2})_(\d{2})',name)
    if not match:raise ValueError('Actual acquisition window unavailable')
    y,m,d,h,mi,eh,em=map(int,match.groups());start=datetime(y,m,d,h,mi);end=start.replace(hour=eh,minute=em)
    if end<start:end+=timedelta(days=1)
    return start.strftime('%Y年%m月%d日-%H:%M-')+end.strftime('%H:%M' if end.date()==start.date() else '%Y年%m月%d日-%H:%M')


def safe_path(root,path):
    path=Path(path)
    if not path.is_absolute() or not path.is_relative_to(root) or path.resolve()!=path or any(x.is_symlink() for x in [path,*path.parents]):
        raise ValueError('Unsafe media path')
    if path.suffix not in ('.mp4','.zip'):raise ValueError('Not media')
    return path


def copy_exact(root,source,target):
    source=safe_path(root,source);target=safe_path(root,target);digest=sha256(source)
    if target.exists():
        if sha256(target)!=digest:raise ValueError('Name collision with different content')
    else:
        target.parent.mkdir(parents=True,exist_ok=True)
        # Exclusive create; never replace somebody else's similarly named file.
        with source.open('rb') as src,target.open('xb') as dst:shutil.copyfileobj(src,dst)
        if sha256(target)!=digest:raise ValueError('Copy failed integrity check')
    return {'path':str(target),'sha256':digest,'size':target.stat().st_size}


def prepare_package(root,destination,source,clips):
    root=Path(root).resolve();destination=Path(destination);source=Path(source)
    with locked(root):
        base=layout(root);prefix=window_prefix(source);items=[]
        orig=base/'原片'/f'{prefix}-原片1.mp4';copy_exact(root,source,orig)
        for path in set((source,orig)):
            items.append({'path':str(path),'sha256':sha256(path),'kind':'原片','name':orig.name})
        prepared=[]
        for c in clips:
            if sha256(c['path'])!=c['sha256']:raise ValueError('Clip hash mismatch')
            title=c['title']
            if not title or any(x in title for x in ('/','\\','\0')):raise ValueError('Unsafe title')
            target=base/'切片'/f'{prefix}-切片{c["id"]:02d}-{title}.mp4'
            copy_exact(root,Path(c['path']),target);prepared.append(c|{'path':str(target)})
            for path in {Path(c['path']),target,*[Path(x) for x in c.get('cleanup_paths',[])]}:
                if sha256(path)!=c['sha256']:raise ValueError('Tracked clip copy mismatch')
                items.append({'path':str(path),'sha256':c['sha256'],'kind':'切片','name':target.name})
        archive=base/'待发送ZIP'/destination.name
        record=root/'data/media_lifecycle/packages'/f'{ident(archive)}.json'
        value={'owner':str(destination.parent),'archive':str(archive),'prefix':prefix,'items':sorted(items,key=lambda x:x['path']),'delivered':False}
        if record.exists():
            old=read(record)
            if {k:v for k,v in old.items() if k!='delivered'}!={k:v for k,v in value.items() if k!='delivered'}:raise ValueError('Package preparation changed')
        else:atomic_json(record,value)
        return archive,orig,prepared


def stage(root,owner,archives,*,verified=False,extra_files=()):
    if verified is not True:raise ValueError('Delivery not verified')
    root=Path(root).resolve();owner=Path(owner);archive_set={str(x) for x in archives}
    with locked(root):
        base=layout(root);folder=root/'data/media_lifecycle/packages'
        records=[(p,read(p)) for p in sorted(folder.glob('*.json'))]
        chosen=[(p,r) for p,r in records if r['archive'] in archive_set and r['owner']==str(owner)]
        if {r['archive'] for _,r in chosen}!=archive_set:raise ValueError('Missing package provenance')
        for p,r in chosen:
            archive=safe_path(root,r['archive'])
            if not r['delivered']:
                r['items'].append({'path':str(archive),'sha256':sha256(archive),'kind':'ZIP','name':archive.name})
                r['delivered']=True;atomic_json(p,r)
        # No moving shared videos while a prepared package still needs them.
        pending={i['path'] for _,r in records if not r['delivered'] for i in r['items']}
        rows={i['path']:i for _,r in records if r['delivered'] for i in r['items']}
        extra_record=owner/'media_extra_files.json'
        extras=read(extra_record) if extra_record.exists() else {}
        for path in extra_files:
            path=safe_path(root,path)
            if str(path) not in extras and path.exists():extras[str(path)]={'path':str(path),'sha256':sha256(path),'kind':'ZIP','name':path.name}
        atomic_json(extra_record,extras);rows.update(extras)
        result={'status':'staged','moved':[],'retained_shared':[]}
        for name,item in rows.items():
            if name in pending:result['retained_shared'].append(name);continue
            src=safe_path(root,name);key=ident(src);receipt=root/'data/media_lifecycle/moves'/f'{key}.json'
            target=base/'已发送'/ident(owner)[:12]/item['kind']/key[:12]/item['name']
            if receipt.exists():
                move=read(receipt)
                if move['sha256']!=item['sha256']:raise ValueError('Move identity changed')
                if move['status'] in ('moved','deleted'):continue
                target=Path(move['destination'])
            else:
                if not src.exists():raise ValueError('Source missing before move')
                move={'source':str(src),'destination':str(target),'sha256':item['sha256'],'size':src.stat().st_size,'kind':item['kind'],'status':'intent','owner':str(owner)}
                atomic_json(receipt,move)
            safe_path(root,target)
            if target.exists():
                if src.exists() or sha256(target)!=item['sha256']:raise ValueError('Move outcome ambiguous')
            else:
                if sha256(src)!=item['sha256']:raise ValueError('Source changed before move')
                target.parent.mkdir(parents=True,exist_ok=True);src.rename(target)
            move.update(status='moved',moved_at=datetime.now(timezone.utc).isoformat());atomic_json(receipt,move);result['moved'].append(str(target))
        atomic_json(owner/'media_staged.json',result)
        return result


def resume_registered_delivery(job):
    """Replay only a fully verified admitted delivery; never re-open or resend media."""
    root=Path(job['root']).resolve()
    from .temporal_pilot.store import Store
    from .temporal_pilot.contracts import identity
    if job.get('processor') not in ('doubao_product_v1','speech_sentence_pause_v2') or job.get('id')!=identity(job['source_sha256'],job['model']):return None
    owner=root/'data/temporal_pilot/jobs'/job['id']/'product_v1/delivery'
    result_path=owner/'delivery_result.json'
    if not result_path.exists() or read(result_path).get('status')!='complete':return None
    saved=Store(root).get(job['id'])
    if saved['job']!=job:raise ValueError('Stored admission differs')
    manifest=read(owner/'package_manifest.json');proofs=read(result_path)['packages']
    if manifest['source_sha256']!=job['source_sha256'] or len(proofs)!=len(manifest['packages']):raise ValueError('Completed delivery differs')
    from .api_delivery_receipt import verify_message
    for i,p in enumerate(manifest['packages'],1):
        journal=owner/f'cloud_{i:02d}';pin=read(journal/'delivery_identity.json')
        if pin['package']!=p:raise ValueError('Pinned package differs')
        c=pin['config'];sent=read(journal/'send.json');text=read(journal/'send_intent.json')['text']
        verify_message({'ok':True,'data':read(journal/'message_readback.json')},sent['message_id'],c['chat_id'],c['app_id'],text=text)
    with hold_resources(root,['clipping','delivery'],'resume_staged_delivery'):
        stage(root,owner,[Path(p['path']) for p in manifest['packages']],verified=True,
              extra_files=[owner/f'cloud_{i:02d}'/'download_verified.zip' for i in range(1,len(proofs)+1)])
        result={'status':'complete','packages':len(proofs),'delivery':str(result_path)}
        Store(root).update(job['id'],'complete',{'step':'register',**result})
        return result


def sweep(root):
    root=Path(root).resolve();result={'status':'complete','deleted_files':0,'deleted_bytes':0,'blocked':[]}
    with hold_resources(root,['delivery'],'sent_media_sweep'),locked(root):
        sent=root/'自动化切片/已发送'
        for receipt in sorted((root/'data/media_lifecycle/moves').glob('*.json')):
            r=read(receipt)
            if r['status'] not in ('moved','delete_intent'):continue
            try:
                check_control(root);path=safe_path(root,r['destination'])
                if not path.is_relative_to(sent):raise ValueError('Destination outside sent area')
                if not path.exists():
                    r['status']='missing_after_intent' if r['status']=='delete_intent' else 'missing';atomic_json(receipt,r);continue
                if sha256(path)!=r['sha256']:raise ValueError('Sent media changed')
                r['status']='delete_intent';atomic_json(receipt,r);path.unlink()
                r.update(status='deleted',deleted_at=datetime.now(timezone.utc).isoformat());atomic_json(receipt,r)
                result['deleted_files']+=1;result['deleted_bytes']+=r['size']
                parent=path.parent
                while parent!=sent:
                    try:parent.rmdir()
                    except OSError:break
                    parent=parent.parent
            except (ValueError,OSError) as e:result['blocked'].append({'receipt':str(receipt),'reason':str(e)})
        atomic_json(root/'data/media_lifecycle/last_sweep.json',result)
    return result


def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['sweep']);p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);a=p.parse_args()
    if not enabled(a.root):print(json.dumps({'status':'disabled'}));return
    try:result=sweep(a.root)
    except (BlockingIOError,RuntimeError) as e:result={'status':'held','reason':str(e)}
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
