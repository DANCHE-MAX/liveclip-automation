"""Clean only exact local ZIPs after fresh group/message/permission verification.
Recipient download acknowledgement is not required. No remote writes or sends.
Independent source/clip files remain held until their owners prove no references.
"""
import argparse
from datetime import datetime, timezone
import json
import zipfile
from pathlib import Path
from .large_cloud_delivery import BotCLI, read, sha256, verify_group_access
from .api_delivery_receipt import verify_message
from .doubao_audio import atomic_json
from .workflow_locks import hold_resources, check_control


def checked_path(root, path):
    path = Path(path)
    if not path.is_absolute() or not path.is_relative_to(root/'outputs'):
        raise ValueError('Cleanup path outside outputs')
    if any(p.is_symlink() for p in [path, *path.parents]):
        raise ValueError('Symlink cleanup forbidden')
    if path.resolve() != path or path.suffix != '.zip':
        raise ValueError('Noncanonical ZIP path')
    return path


def cleanup_package(root, journal, config, adapter, *, apply=False):
    # Caller holds delivery lock; all remote operations are read-only.
    root = Path(root).resolve(); journal = Path(journal)
    if not journal.resolve().is_relative_to(root/'outputs') or journal.is_symlink():
        raise ValueError('Invalid journal')
    receipt = journal/'cleanup_receipt.json'
    identity = read(journal/'delivery_identity.json'); package = identity['package']
    if any(identity['config'].get(k) != config.get(k) for k in ('chat_id','app_id')):
        raise ValueError('Configured group or sender differs')
    if receipt.exists() and read(receipt).get('status') == 'complete':
        old = read(receipt)
        if old.get('package_sha256') != package['sha256']:
            raise ValueError('Cleanup identity changed')
        return old
    archive = checked_path(root, package['path'])
    if archive.parent != journal.parent:
        raise ValueError('Archive not in this batch')
    paths = [archive, checked_path(root, journal/'download_verified.zip')]
    token = read(journal/'finish.json')['file_token']
    digest = read(journal/'download_verification.json')
    if (digest.get('token') != token or digest.get('sha256') != package['sha256']
            or digest.get('owner_bot_bytes_verified') is not True):
        raise ValueError('Remote byte proof missing')
    sent = read(journal/'send.json'); intent = read(journal/'send_intent.json')
    message = adapter.call(['im','+messages-mget','--message-ids',sent['message_id'],'--no-reactions'])
    proof = verify_message({'ok':True,'data':message},sent['message_id'],config['chat_id'],config['app_id'],text=intent['text'])
    public,members = adapter.permissions(token)
    verify_group_access(public,members,config['chat_id'])
    meta = adapter.call(['drive','metas','batch_query','--data',json.dumps({'request_docs':[{'doc_token':token,'doc_type':'file'}],'with_url':True})])
    matches = [m for m in meta['metas'] if m.get('doc_token') == token and m.get('title') == archive.name and m.get('url')]
    if len(matches) != 1 or matches[0]['url'] not in intent['text'] or archive.name not in intent['text']:
        raise ValueError('Message and remote file do not match')
    previous = read(receipt) if receipt.exists() else {}
    if previous and previous.get('package_sha256') != package['sha256']:
        raise ValueError('Cleanup identity changed')
    already = previous.get('deleted',[])
    if any(Path(item['path']).exists() for item in already):
        raise ValueError('Previously deleted file recreated; retain it')
    candidates = []
    for path in paths:
        if path.exists():
            if not path.is_file() or sha256(path) != package['sha256'] or path.stat().st_size != package['size']:
                raise ValueError('Local ZIP changed: '+path.name)
            candidates.append({'path':str(path),'sha256':package['sha256'],'size':path.stat().st_size})
    value = {'status':'ready','checked_at':datetime.now(timezone.utc).isoformat(),
             'package_sha256':package['sha256'],'message':proof,'file_token':token,
             'files':candidates,'absent_before':[str(p) for p in paths if not p.exists()],
             'recipient_ack_required':False,'source_clip_status':'retained_dependency_unknown',
             'remote_deletions':0,'deleted_bytes':sum(x['size'] for x in already),'deleted':already}
    atomic_json(journal/'cleanup_preview.json',value)
    if not apply:return value
    for item in candidates:
        if zipfile.is_zipfile(item['path']):
            with zipfile.ZipFile(item['path']) as archive_contents:
                inventory = [{'name':x.filename,'bytes':x.file_size,'crc':x.CRC} for x in archive_contents.infolist()]
                contents = json.loads(archive_contents.read('交付清单.json')) if '交付清单.json' in archive_contents.namelist() else None
            atomic_json(journal/'retained_zip_inventory.json',{'package_sha256':package['sha256'],'entries':inventory,'manifest':contents})
            break
    # Durable identity per file. A crash after unlink is reported unknown, never fabricated as deleted.
    atomic_json(receipt,value | {'status':'in_progress'})
    for item in candidates:
        check_control(root)
        path = checked_path(root,item['path'])
        if sha256(path) != item['sha256']:raise ValueError('File changed before unlink')
        before = path.stat()
        atomic_json(journal/'cleanup_intent.json',item)
        if path.stat() != before:raise ValueError('File changed during cleanup')
        path.unlink()
        value['deleted'].append(item);value['deleted_bytes'] += item['size']
        atomic_json(receipt,value | {'status':'in_progress'})
    value['status'] = 'complete'
    atomic_json(receipt,value)
    return value


def run(root, manifest, *, apply=False):
    root = Path(root).resolve(); manifest = Path(manifest).resolve()
    from .media_lifecycle import enabled
    if apply and enabled(root):raise ValueError('Immediate deletion replaced by sent-folder lifecycle')
    if not manifest.is_relative_to(root/'outputs') or manifest.name != 'package_manifest.json':
        raise ValueError('Expected local package manifest')
    policy = read(root/'config/group_cleanup.json')
    if policy.get('enabled') is not True:raise ValueError('Cleanup disabled')
    results = []
    with hold_resources(root,['delivery'],'cloud_cleanup'):
        for index, package in enumerate(read(manifest)['packages'],1):
            journal = manifest.parent/f'cloud_{index:02d}'
            identity = read(journal/'delivery_identity.json')
            if identity['package'] != package:raise ValueError('Manifest identity changed')
            config = identity['config']
            if config['chat_id'] != policy['chat_id'] or config['app_id'] != policy['app_id']:
                raise ValueError('Group outside cleanup policy')
            results.append(cleanup_package(root,journal,config,BotCLI(root,config),apply=apply))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument('--manifest',type=Path,required=True)
    parser.add_argument('--apply',action='store_true')
    args = parser.parse_args()
    print(json.dumps(run(args.root,args.manifest,apply=args.apply),ensure_ascii=False))

if __name__ == '__main__':main()
