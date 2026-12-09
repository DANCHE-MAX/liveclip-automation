"""Deliver prepared ZIPs only after verified whole-batch completion announcement."""
import argparse,fcntl,hashlib,json
from pathlib import Path
from .large_cloud_delivery import read,build_topic_zip,deliver
from .doubao_audio import atomic_json
from .workflow_locks import hold_resources

def batch_mode(root):
    p=Path(root)/'config/clip_progress.json'
    return p.exists() and read(p).get('enabled') is True and read(p).get('deliver_after_batch') is True

def finish_text(key,snapshot):
    n=sum(s['exported'] for s in snapshot)
    return f'【批次 {key}】整批视频已完成剪辑。\n本次完成{len(snapshot)}条原片处理，出切片{n}条。\n初切候选{sum(s["initial"] for s in snapshot)}条，未通过{sum(s["rejected"] for s in snapshot)}条。\n'+('接下来发送本批ZIP文件。' if n else '本批没有合格切片，不发送空ZIP。')

def require_finished(root,batch):
    if batch.get('finished') is not True:raise ValueError('Batch not finished')
    key=hashlib.sha256((batch['id']+'-finish').encode()).hexdigest()[:40]
    folder=Path(root)/'data/clip_progress/messages'/key
    if not (folder/'verified.json').is_file():raise ValueError('Completion announcement not verified')
    proof=read(folder/'verified.json');intent=read(folder/'intent.json');config=read(Path(root)/'config/clip_progress.json')
    if proof.get('text')!=batch['finish_text'] or proof.get('message_id') not in batch['messages'] or proof.get('message_exists') is not True or proof.get('chat_id')!=config['chat_id'] or proof.get('sender_id')!=config['app_id'] or intent.get('text')!=batch['finish_text']:raise ValueError('Completion proof differs')
    return proof

def prepare_legacy(root,job,folder):
    from .temporal_pilot.gates import final_gate
    from .media_lifecycle import window_prefix
    output=Path(job['output'])/('quality_v1' if job.get('processor')=='audio_grounded_v1' else '')
    final_gate({**job,'output':str(output)})
    report=read(output/'review_report.json');clips=[]
    for i,c in enumerate(report['accepted'],1):
        clips.append({'id':i,'title':f'商品讲解{i:02d}','path':c['final_path'],'sha256':c['sha256'],'source_start':c['start'],'source_end':c['end']})
    package=build_topic_zip(folder/(window_prefix(job['source'])+f'-第1包共1包-切片{len(clips)}-商品讲解.zip'),job['source'],clips,'商品讲解')
    manifest={'source_sha256':job['source_sha256'],'packages':[package]};atomic_json(folder/'package_manifest.json',manifest)
    config=read(root/'config/feishu_large_cloud_delivery.json');config['allowed_manifest']=str((folder/'package_manifest.json').relative_to(root));atomic_json(folder/'cloud_config.json',config)
    return folder/'package_manifest.json',folder/'cloud_config.json'

def tick(root):
    root=Path(root).resolve()
    from .acquisition_cycle import feedback_tick
    feedback_tick(root)
    if not batch_mode(root):return {'status':'disabled'}
    from .clip_progress import rows,summarize
    state=read(root/'data/clip_progress/state.json');base=root/'data/clip_progress/batch_delivery';base.mkdir(exist_ok=True)
    with (base/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        tasks={json.loads(t['job'])['source_sha256']:t for t in rows(root/'data/temporal_pilot/tasks.sqlite3','SELECT * FROM tasks')}
        for batch in state['batches']:
            if not batch.get('finished'):continue
            require_finished(root,batch)
            folder=base/batch['id'];folder.mkdir(exist_ok=True)
            if (folder/'complete.json').exists():continue
            # Fresh per-source completion evidence; unfinished or unknown never publishes.
            for source in batch['sources']:
                task=tasks[source['sha']];job=json.loads(task['job']);r=summarize(job,task['status'])
                if task['status'] not in ('complete','no_qualifying_clips') or r['exported'] is None:raise ValueError('Source not complete')
            for source in batch['sources']:
                task=tasks[source['sha']];job=json.loads(task['job']);r=summarize(job,task['status'])
                if not r['exported']:continue
                receipt=folder/(source['sha']+'.json')
                if receipt.exists():continue
                with hold_resources(root,['clipping'],'batch_zip_delivery'):
                    if job.get('processor') in ('doubao_product_v1','speech_sentence_pause_v2'):
                        out=Path(job['output'])/'product_v1/delivery';mp=out/'package_manifest.json';cp=out/'cloud_config.json'
                    else:
                        out=folder/source['sha'];out.mkdir(exist_ok=True);mp=out/'package_manifest.json';cp=out/'cloud_config.json'
                        if not mp.exists():mp,cp=prepare_legacy(root,job,out)
                    result=deliver(root,cp,mp);atomic_json(receipt,{'status':'complete','proofs':result})
            atomic_json(folder/'complete.json',{'status':'complete','sources':len(batch['sources'])})
    feedback_tick(root)
    return {'status':'ok'}

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);a=p.parse_args();base=a.root/'data/clip_progress';base.mkdir(parents=True,exist_ok=True)
    try:result=tick(a.root)
    except (BlockingIOError,RuntimeError) as e:result={'status':'waiting','reason':type(e).__name__}
    except Exception as e:result={'status':'error','reason':type(e).__name__}
    atomic_json(base/'batch_delivery_status.json',result);print(json.dumps(result))
if __name__=='__main__':main()
