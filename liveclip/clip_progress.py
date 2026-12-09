"""Read-only clipping observer with authorized, pinned group progress messages."""
import signal
import argparse,fcntl,hashlib,json,os,re,selectors,sqlite3,subprocess,time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from .doubao_audio import atomic_json
from .large_cloud_delivery import BotCLI,read
from .api_delivery_receipt import verify_message
ROOT=Path(__file__).resolve().parents[1]
FINAL={'complete','no_qualifying_clips'}

def reason_text(row):
    last=row.get('last_attempt',row);audit=last.get('audit',{})
    known={'Invalid model timing':'模型时间定位无效','No observed quiet gap close to model times':'候选切点附近没有可验证的停顿','Semantic boundary quote does not match source ASR':'片段首尾文本与原音频转写不一致','Insufficient distinct product facts':'独立商品信息不足','Overlap with accepted clip':'与已通过片段重叠','Overlapping selected excerpt':'与已选片段重叠','Bounded 2 corrections exhausted':'两次有限修正后仍未通过'}
    known['Candidate exceeds 30-second limit']='候选片段超过30秒，需重新选择完整短段'
    value=str(row.get('reason','审核未通过，具体原因未记录'))
    value=known.get(value,value)
    if audit.get('reason'):value+='；'+str(audit['reason'])
    # Report business reasons only; paths and credentials never belong in group output.
    value=re.sub(r'/(?:Users|tmp|private)/\S+','[本地证据路径]',value)
    value=re.sub(r'(?i)(token|secret|authorization|api_key)\s*[:=]\s*\S+',r'\1=[已隐藏]',value)
    return value[:600]

def summarize(job,status):
    base=Path(job['output']);processor=job.get('processor')
    result={'initial':None,'accepted':None,'rejected':None,'pending':None,'exported':None,'reasons':[]}
    if processor in ('doubao_product_v1','speech_sentence_pause_v2'):
        out=base/'product_v1';p=out/'selection.json'
        if not p.exists():return result
        candidates=read(p)['candidates'];ids=[c['id'] for c in candidates]
        rows=[read(p) for p in sorted(out.glob('candidate_*/result.json'))]
        accepted=[r for r in rows if r['status']=='accepted'];rejected=[r for r in rows if r['status']=='rejected']
        aid=[r['id'] for r in accepted];rid=[r['id'] for r in rejected]
        exported=None;mp=out/'delivery_manifest.json'
        if mp.exists():
            m=read(mp)
            if m['source_sha256']!=job['source_sha256']:raise ValueError('Export source differs')
            exported=len(m['clips'])
    else:
        out=base/'quality_v1' if processor=='audio_grounded_v1' else base;p=out/'review_report.json'
        if not p.exists():return result
        r=read(p)
        if r.get('source_sha256')!=job['source_sha256']:raise ValueError('Report source differs')
        if 'accepted' not in r or 'rejected' not in r:return result
        accepted=r['accepted'];rejected=r['rejected']
        if processor=='audio_grounded_v1':
            sp=out/'selection.json'
            if not sp.exists():return result
            ids=[c['candidate_index'] for c in read(sp)['candidates']]
            aid=[c['candidate_index']//2 for c in accepted]
            rid=[c.get('candidate',c.get('candidate_index')) for c in rejected]
        else:
            if 'semantic_candidates' not in r:return result
            # Early rejected candidates are removed from semantic_candidates.
            ids=sorted({c['candidate_index'] for c in r['semantic_candidates']}|{c['candidate_index'] for c in rejected})
            aid=[c['candidate_index'] for c in accepted];rid=[c['candidate_index'] for c in rejected]
        exported=sum(bool(c.get('sha256') and c.get('final_path')) for c in accepted) if status=='complete' else None
    if len(ids)!=len(set(ids)) or len(aid)!=len(set(aid)) or len(rid)!=len(set(rid)) or set(aid)&set(rid) or not (set(aid)|set(rid))<=set(ids):raise ValueError('Candidate identities inconsistent')
    pending=len(ids)-len(aid)-len(rid)
    if status=='no_qualifying_clips' and not aid and pending==0:exported=0
    if status=='complete' and (pending or exported!=len(aid)):exported=None
    result.update(initial=len(ids),accepted=len(aid),rejected=len(rid),pending=pending,exported=exported,
                  reasons=[{'id':i,'reason':reason_text(r)} for i,r in zip(rid,rejected)])
    return result

def question_batch(event,config,batches):
    if event.get('chat_id')!=config['chat_id'] or event.get('sender_type')!='user' or event.get('message_type')!='text':return None
    if not any(m.get('id')==config['bot_open_id'] for m in event.get('mentions',[])):return None
    text=event.get('content','')
    if not any(s in text for s in ('切分','初切','切片','剪辑','通过','原因','进度','批次')):return None
    explicit=re.search(r'CP-[A-Za-z0-9-]+',text)
    if explicit:return explicit[0] if any(b['id']==explicit[0] for b in batches) else 'unknown'
    for b in batches:
        if event.get('reply_to') in b.get('messages',[]) or event.get('root_id') in b.get('messages',[]):return b['id']
    return batches[-1]['id'] if batches else 'unknown'

def rows(path,query):
    with sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row;return [dict(r) for r in db.execute(query)]

class Progress:
    def __init__(self,root,client=None):
        self.root=Path(root);self.base=self.root/'data/clip_progress';self.base.mkdir(parents=True,exist_ok=True)
        self.config=read(self.root/'config/clip_progress.json');self.client=client or BotCLI(root,self.config)
        self.state_path=self.base/'state.json';self.state=read(self.state_path) if self.state_path.exists() else {'batches':[],'ignored':[]}
    def save(self):atomic_json(self.state_path,self.state)
    def send(self,key,text,parent=None):
        key=hashlib.sha256(key.encode()).hexdigest()[:40];folder=self.base/'messages'/key;folder.mkdir(parents=True,exist_ok=True)
        intent=folder/'intent.json';receipt=folder/'receipt.json';value={'text':text,'parent':parent,'chat_id':self.config['chat_id'],'app_id':self.config['app_id']}
        if intent.exists():
            if read(intent)!=value:raise ValueError('Frozen notification differs')
            if not receipt.exists():raise RuntimeError('Notification outcome unknown; manual reconciliation required')
        else:
            atomic_json(intent,value)
            args=['im','+messages-reply','--message-id',parent] if parent else ['im','+messages-send','--chat-id',self.config['chat_id']]
            r=self.client.call(args+['--text',text,'--idempotency-key',key]);atomic_json(receipt,r)
        r=read(receipt);proof=folder/'verified.json'
        if not proof.exists():
            m=self.client.call(['im','+messages-mget','--message-ids',r['message_id'],'--no-reactions'])
            atomic_json(proof,verify_message({'ok':True,'data':m},r['message_id'],self.config['chat_id'],self.config['app_id'],text=text))
        return r['message_id']
    def snapshot(self,batch,tasks):
        output=[]
        for source in batch['sources']:
            task=tasks.get(source['sha']);item={'source':Path(source['path']).name,'status':task['status'] if task else 'queued'}
            if task:
                try:item.update(summarize(json.loads(task['job']),task['status']))
                except (ValueError,KeyError,TypeError,OSError):item.update(initial=None,exported=None,error='统计证据不完整或不一致')
                if item['status'] not in FINAL and item['status'] in ('needs_reconciliation','blocked_input','failed'):
                    detail=json.loads(task['detail']);item['error']=reason_text({'reason':detail.get('reason','流程异常，等待核对')})
            output.append(item)
        return output
    def tick(self):
        if self.config.get('enabled') is not True:return
        observed=rows(self.root/'data/temporal_pilot/discovery.sqlite3','SELECT * FROM observed WHERE historical=0')
        tasks={json.loads(t['job'])['source_sha256']:t for t in rows(self.root/'data/temporal_pilot/tasks.sqlite3','SELECT * FROM tasks')}
        known=set(self.state['ignored'])|{s['sha'] for b in self.state['batches'] for s in b['sources']}
        new=[]
        for s in observed:
            if s['sha'] in known:continue
            if 'already_finished' in s['detail']:
                self.state['ignored'].append(s['sha']);continue
            if s['status'] in ('ready','submitting','submitted','submission_waiting','submission_unknown') and Path(s['path']).is_file():new.append({'sha':s['sha'],'path':s['path']})
        from .acquisition_cycle import status as cycle_status, groups, feedback_tick
        if cycle_status(self.root)['enabled']:
            for group in groups(self.root):
                existing=[b for b in self.state['batches'] if b['id']==group['id']]
                if existing:
                    if len(existing)!=1 or existing[0]['sources']!=group['sources']:raise ValueError('Frozen cycle notification membership changed')
                    continue
                assigned={s['sha'] for b in self.state['batches'] for s in b['sources']}
                if any(s['sha'] in assigned for s in group['sources']):raise ValueError('Cycle source already belongs to another notification batch')
                self.state['batches'].append({**group,'messages':[]});self.save()
                known.update(s['sha'] for s in group['sources'])
        elif new:
            bid='CP-'+datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d-%H%M%S')+'-'+hashlib.sha256(json.dumps(new).encode()).hexdigest()[:4]
            self.state['batches'].append({'id':bid,'sources':new,'messages':[]});self.save()
        for batch in self.state['batches']:
            key=batch['id'];snapshot=self.snapshot(batch,tasks);batch['snapshot']=snapshot
            if 'start_text' not in batch:
                batch['start_text']=f'【批次 {key}】\n已接收到蝉管家下载的原片{len(batch["sources"])}条，已进入自动剪辑队列，按顺序处理。\n剪辑完成后将汇总切片数量；可 @我询问“初次切分几条”或附上批次编号。';self.save()
            if not batch.get('started'):
                mid=self.send(key+'-start',batch['start_text']);batch['messages'].append(mid);batch['started']=True;self.save()
            if not batch.get('finished') and all(s['status'] in FINAL and s.get('exported') is not None for s in snapshot):
                if 'finish_text' not in batch:
                    from .batch_delivery import finish_text
                    batch['finish_text']=finish_text(key,snapshot);self.save()
                mid=self.send(key+'-finish',batch['finish_text']);batch['messages'].append(mid);batch['finished']=True;self.save()
            errors=[s for s in snapshot if s.get('error')]
            if errors and not batch.get('alerted'):
                if 'alert_text' not in batch:
                    batch['alert_text']=f'【批次 {key}】\n有{len(errors)}条原片处理需要核对，尚未整批完成。\n'+'\n'.join(s['source']+'：'+s['error'] for s in errors);self.save()
                self.send(key+'-alert',batch['alert_text']);batch['alerted']=True
        self.save();feedback=feedback_tick(self.root);atomic_json(self.base/'heartbeat.json',{'status':'ok','at':time.time(),'batches':len(self.state['batches']),'acquisition_feedback':feedback.get('status','ok')})
    def answer(self,event):
        bid=question_batch(event,self.config,self.state['batches'])
        if bid is None:return
        mid=event.get('message_id')
        if not isinstance(mid,str) or not mid.startswith('om_'):return
        # Freeze reply at first processing so replay cannot change counts or duplicate it.
        p=self.base/'answers'/f'{hashlib.sha256(mid.encode()).hexdigest()}.json';p.parent.mkdir(exist_ok=True)
        if p.exists():parts=read(p)['parts']
        else:
            batch=next((b for b in self.state['batches'] if b['id']==bid),None)
            if batch is None:text='没有找到对应批次，请附上通知里的 CP- 开头批次编号。'
            else:
                tasks={json.loads(t['job'])['source_sha256']:t for t in rows(self.root/'data/temporal_pilot/tasks.sqlite3','SELECT * FROM tasks')}
                ss=self.snapshot(batch,tasks);known=[s for s in ss if s.get('initial') is not None]
                text=f'【批次 {bid}】\n原片{len(ss)}条，完成{sum(s["status"] in FINAL and s.get("exported") is not None for s in ss)}条。\n'
                if len(known)!=len(ss):text+=f'其中{len(ss)-len(known)}条尚无完整初切统计，以下仅为已知结果。\n'
                text+=f'初次切分{sum(s["initial"] for s in known)}条候选视频，有{sum(s["accepted"] for s in known)}条通过检验，有{sum(s["rejected"] for s in known)}条未通过，{sum(s["pending"] for s in known)}条待检验。\n'
                text+='已确认导出切片'+str(sum(s['exported'] for s in ss if s.get('exported') is not None))+'条；初切候选不等于最终成片。\n'
                for s in ss:
                    for r in s.get('reasons',[]):text+=f'未通过｜{s["source"]}｜候选{r["id"]}：{r["reason"]}\n'
                    if s.get('error'):text+=s['source']+'：'+s['error']+'\n'
            parts=[text[i:i+2000] for i in range(0,len(text),2000)];atomic_json(p,{'parts':parts})
        for i,text in enumerate(parts):self.send('reply-'+mid+'-'+str(i),text,parent=mid)

def split_lines(buffer,chunk):
    parts=(buffer+chunk).split(b'\n')
    return [x.decode('utf-8') for x in parts[:-1]],parts[-1]

def run(root):
    def stop(signum,frame):raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM,stop)
    service=Progress(root)
    with (service.base/'service.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        # Pin bot/group against an independently read existing message, without new auth.
        probe=service.client.call(['im','+messages-mget','--message-ids',service.config['identity_probe_message'],'--no-reactions'])['messages']
        if len(probe)!=1 or probe[0]['chat_id']!=service.config['chat_id'] or probe[0]['sender']['id']!=service.config['app_id'] or probe[0]['sender'].get('open_bot_id')!=service.config['bot_open_id']:raise ValueError('Bot/group identity differs')
        while True:
            env={**os.environ,'LARKSUITE_CLI_NO_UPDATE_NOTIFIER':'1','LARKSUITE_CLI_NO_SKILLS_NOTIFIER':'1'}
            child=subprocess.Popen([service.config.get('cli_path','lark-cli'),'--profile',service.config['profile'],'event','consume','im.message.receive_v1','--as','bot','--timeout','1h'],cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
            sel=selectors.DefaultSelector();sel.register(child.stderr,selectors.EVENT_READ,'err');sel.register(child.stdout,selectors.EVENT_READ,'out');ready=False;next_tick=0;buffers={'err':b'','out':b''};waiting=[]
            try:
                while child.poll() is None:
                    for key,_ in sel.select(timeout=1):
                        chunk=os.read(key.fileobj.fileno(),65536)
                        if not chunk:
                            sel.unregister(key.fileobj);continue
                        lines,buffers[key.data]=split_lines(buffers[key.data],chunk)
                        for line in lines:
                            if key.data=='err':
                                print(line,flush=True)
                                if '[event] ready event_key=im.message.receive_v1' in line:ready=True;atomic_json(service.base/'listener.json',{'status':'ready','at':time.time()})
                            else:waiting.append(line)
                    if ready:
                        for line in waiting:
                            try:service.answer(json.loads(line))
                            except Exception as e:atomic_json(service.base/'event_error.json',{'type':type(e).__name__,'at':time.time()})
                        waiting=[]
                    if time.monotonic()>=next_tick:
                        try:service.tick()
                        except Exception as e:atomic_json(service.base/'heartbeat.json',{'status':'error','type':type(e).__name__,'at':time.time()})
                        next_tick=time.monotonic()+60
            finally:
                sel.close()
                if child.poll() is None:child.terminate()
                child.wait(timeout=15)
            atomic_json(service.base/'listener.json',{'status':'reconnecting','code':child.returncode,'at':time.time()});time.sleep(30)

def main():
    p=argparse.ArgumentParser();p.add_argument('command',choices=['run','tick']);p.add_argument('--root',type=Path,default=ROOT);a=p.parse_args()
    if a.command=='run':run(a.root)
    else:Progress(a.root).tick()
if __name__=='__main__':main()
