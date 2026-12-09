import hashlib
import json
import sqlite3
import zipfile
from pathlib import Path

ACCOUNT='1795124141125659'
def put(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value));return path

def source(root, number=0, zero=False):
    from liveclip.temporal_pilot.contracts import identity,MODEL
    from liveclip.clipping_sop import StepJournal,REQUIRED_CHECKS
    root=Path(root);original=root/f'source{number}.mp4';original.write_bytes(f'original-{number}'.encode());sha=hashlib.sha256(original.read_bytes()).hexdigest()
    manifest=put(root/'data/temporal_pilot/inbox'/sha/'manifest.json',{'source':str(original),'source_sha256':sha})
    jid=identity(sha,MODEL);out=root/'data/temporal_pilot/jobs'/jid;clip=out/'clip.mp4';clip.parent.mkdir(parents=True,exist_ok=True);clip.write_bytes(f'clip-{number}'.encode());ch=hashlib.sha256(clip.read_bytes()).hexdigest()
    report={'source_sha256':sha,'status':'no_qualifying_clips' if zero else 'complete','semantic_candidates':[] if zero else [{'candidate_index':0}], 'accepted':[] if zero else [{'candidate_index':0,'sha256':ch,'final_path':str(clip)}], 'rejected':[]}
    put(out/'review_report.json',report)
    proof=put(out/'source_proof.json',{'source_sha256':sha});journal=StepJournal(root/'data/temporal_pilot/inbox'/sha/'steps.json')
    for step in range(1,8):journal.record(step,{k:True for k in REQUIRED_CHECKS[step]},[proof])
    job={'id':jid,'model':MODEL,'source_sha256':sha,'source':str(original),'output':str(out),'root':str(root),'sop_state':str(journal.path)}
    p=root/'data/temporal_pilot/tasks.sqlite3';p.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(p) as c:
        c.execute('CREATE TABLE IF NOT EXISTS tasks(id PRIMARY KEY,job,status,detail)')
        c.execute('INSERT INTO tasks VALUES(?,?,?,?)',(job['id'],json.dumps(job),'no_qualifying_clips' if zero else 'complete',json.dumps({'step':'semantic' if zero else 'register','status':'no_qualifying_clips' if zero else 'complete'})))
    return {'stream':'stream','peak':f'2026-12-05T19:{number:02d}:00+08:00','sha256':sha,'path':str(original),'manifest':str(manifest),'job':job,'clip':clip,'clip_sha':ch}

def upload(root,member):
    clip=member['clip'];sha=member['clip_sha'];md5=hashlib.md5(clip.read_bytes()).hexdigest()
    j={'account':ACCOUNT,'sha256':sha,'md5':md5,'path':str(clip),'video_id':'video-'+sha,'status':'complete','upload_readback':{'id':'video-'+sha,'material_id':123,'signature':md5,'request_id':'request'}}
    p=Path(root)/'data/material_worker/queue.sqlite3';p.parent.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(p) as c:
        c.execute('CREATE TABLE IF NOT EXISTS jobs(key PRIMARY KEY,state,next_at)')
        c.execute('INSERT INTO jobs VALUES(?,?,0)',(sha,json.dumps(j)))
    return j

def zip_delivery(root,member,bid='CP-old'):
    root=Path(root);sha=member['sha256'];base=root/'data/clip_progress/batch_delivery'/bid;folder=base/sha;folder.mkdir(parents=True,exist_ok=True)
    cfg={'enabled':True,'chat_id':'chat','app_id':'bot','allowed_manifest':str((folder/'package_manifest.json').relative_to(root))}
    put(root/'config/clip_progress.json',{'enabled':True,'deliver_after_batch':True,'chat_id':'chat','app_id':'bot'})
    state=root/'data/clip_progress/state.json';v=json.loads(state.read_text()) if state.exists() else {'batches':[],'ignored':[]}
    batch={'id':bid,'sources':[{'sha':sha,'path':member['path']}],'finished':True,'messages':['om_finish'],'finish_text':'done-'+bid}
    v['batches'].append(batch);put(state,v)
    key=hashlib.sha256((bid+'-finish').encode()).hexdigest()[:40]
    put(root/'data/clip_progress/messages'/key/'verified.json',{'text':batch['finish_text'],'message_id':'om_finish','message_exists':True,'chat_id':'chat','sender_id':'bot'})
    put(root/'data/clip_progress/messages'/key/'intent.json',{'text':batch['finish_text']})
    archive=folder/'original-clips.zip';contents={'source_sha256':sha,'clips':[{'sha256':member['clip_sha']}],'files':[{'sha256':sha},{'sha256':member['clip_sha']}]}
    with zipfile.ZipFile(archive,'w') as z:z.writestr('交付清单.json',json.dumps(contents))
    package={'path':str(archive),'sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'size':archive.stat().st_size,'source_sha256':sha,'clip_count':1,'topic':'product'}
    put(folder/'package_manifest.json',{'source_sha256':sha,'packages':[package]})
    journal=folder/'cloud_01';put(journal/'delivery_identity.json',{'config':cfg,'package':package})
    token='remote-token';url='https://example.invalid/file/'+token;text=archive.name+' '+url
    put(journal/'finish.json',{'file_token':token})
    put(journal/'download_verification.json',{'token':token,'sha256':package['sha256'],'owner_bot_bytes_verified':True})
    put(journal/'permission_readback.json',{'settings':{'external_access':False,'link_share_entity':'closed','security_entity':'anyone_can_view','share_entity':'only_full_access'},'members':[{'member_type':'openchat','member_id':'chat','perm':'view'}]})
    put(journal/'metadata.json',{'metas':[{'doc_token':token,'title':archive.name,'url':url}]})
    put(journal/'send_intent.json',{'chat_id':'chat','text':text})
    put(journal/'send.json',{'message_id':'om_zip'})
    put(journal/'message_readback.json',{'messages':[{'message_id':'om_zip','chat_id':'chat','sender':{'id':'bot'},'deleted':False,'msg_type':'text','content':text}]})
    proof={'message_id':'om_zip','chat_id':'chat','sender_id':'bot','text':text,'message_exists':True,'remote_bytes_verified':True}
    put(folder/'delivery_result.json',{'status':'complete','packages':[proof]})
    put(base/(sha+'.json'),{'status':'complete','proofs':[proof]});put(base/'complete.json',{'status':'complete','sources':1})
    return folder,journal,package,contents
