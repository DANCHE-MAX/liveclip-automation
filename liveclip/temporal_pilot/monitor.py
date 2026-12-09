"""Read-only duty monitoring. Never schedules, retries, pauses, or sends messages."""
import argparse
import asyncio
from contextlib import contextmanager
from datetime import datetime
import fcntl
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
from zoneinfo import ZoneInfo

from .contracts import QUEUE
from .discovery import mode_at
from liveclip.doubao_audio import atomic_json

ROOT=Path(__file__).resolve().parents[2]
INTERVAL=60
STALE=180
WAIT_WARNING=1800
RUN_WARNING=2100
FINAL={'complete','no_qualifying_clips','cancelled','canceled','terminated','timed_out'}
NAMES={'running':'处理中','queued':'排队中','ok':'阶段已完成','ready':'等待提交','historical':'历史视频','stabilizing':'检查文件完整性','waiting_handoff':'等待下载端交接','submitted':'已提交剪辑','submitting':'正在提交','submission_unknown':'提交结果待核对','submission_waiting':'等待提交条件','blocked':'输入需核对','blocked_input':'输入需核对','needs_reconciliation':'需要核对','failed':'失败','waiting_quota':'等待额度恢复','waiting_resource':'等待资源或暂停解除','complete':'已完成','no_qualifying_clips':'没有合格片段','cancelled':'已取消','canceled':'已取消','unknown':'无法确认','terminated':'已终止','timed_out':'执行超时'}


def readonly_rows(path,query):
    with sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=2) as db:
        db.row_factory=sqlite3.Row;return [dict(r) for r in db.execute(query)]


def service_state(role):
    target=f'gui/{os.getuid()}/com.canotwait.liveclip.temporal-pilot.{role}'
    try:
        r=subprocess.run(['launchctl','print',target],capture_output=True,text=True,timeout=3)
        pid=re.search(r'\bpid = (\d+)',r.stdout);state=re.search(r'\bstate = ([^\n]+)',r.stdout)
        return {'running':r.returncode==0 and bool(pid) and bool(state and state[1].strip()=='running'),'pid':int(pid[1]) if pid else None}
    except (OSError,subprocess.TimeoutExpired) as exc:return {'running':None,'error':type(exc).__name__}


def select_task_ids(tasks,offset,limit=60):
    active=sorted(t['id'] for t in tasks or [] if t['status'] not in FINAL)
    if not active:return set(),0
    offset=offset%len(active);count=min(limit,len(active))
    return {active[(offset+i)%len(active)] for i in range(count)},(offset+count)%len(active)


async def remote_state(tasks,offset=0):
    from temporalio.client import Client
    from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
    from temporalio.api.taskqueue.v1 import TaskQueue
    try:
        client=await asyncio.wait_for(Client.connect('127.0.0.1:7233',namespace='liveclip-pilot'),5)
        healthy=await asyncio.wait_for(client.service_client.check_health(),5)
        if not healthy:raise RuntimeError('Temporal not serving')
    except Exception as exc:
        return {'healthy':False,'error':type(exc).__name__},[{**t,'query_error':'Temporal unavailable','status':'unknown'} if t['status'] not in FINAL else t for t in tasks or []]
    info={'healthy':True,'pollers':{}}
    for name,kind in [('workflow',1),('activity',2)]:
        try:
            result=await asyncio.wait_for(client.workflow_service.describe_task_queue(DescribeTaskQueueRequest(namespace='liveclip-pilot',task_queue=TaskQueue(name=QUEUE),task_queue_type=kind)),5)
            info['pollers'][name]=max((p.last_access_time.seconds+p.last_access_time.nanos/1e9 for p in result.pollers),default=0)
        except Exception as exc:info.setdefault('poller_errors',{})[name]=type(exc).__name__
    semaphore=asyncio.Semaphore(6)
    async def query(t):
        if t['status'] in FINAL:return t
        async with semaphore:
            try:
                handle=client.get_workflow_handle(t['id']);description=await asyncio.wait_for(handle.describe(),5)
                execution=description.status.name
                if execution in ('FAILED','CANCELED','TERMINATED','TIMED_OUT'):
                    return {**t,'status':execution.lower(),'execution_status':execution,'reason':'Temporal execution '+execution}
                if execution=='COMPLETED':
                    state=await asyncio.wait_for(handle.result(),5)
                    if not isinstance(state,dict) or not isinstance(state.get('status'),str):raise ValueError('Missing business result')
                    return {**t,**state,'id':t['id'],'execution_status':execution}
                state=await asyncio.wait_for(handle.query('status'),5)
                # Only a started activity's real recent heartbeat proves capacity
                # is occupied; a workflow's generic "running" label does not.
                pending=description.raw_description.pending_activities
                heartbeat=max((a.last_heartbeat_time.seconds+a.last_heartbeat_time.nanos/1e9 for a in pending if a.state==2),default=0)
                return {**t,**state,'id':t['id'],'execution_status':execution,'activity_heartbeat':heartbeat}
            except Exception as exc:return {**t,'status':'unknown','query_error':type(exc).__name__}
    selected,next_offset=select_task_ids(tasks,offset)
    info['next_query_offset']=next_offset
    observed=await asyncio.gather(*(query(t) if t['status'] in FINAL or t['id'] in selected else unknown_task(t) for t in tasks or []))
    return info,observed


async def unknown_task(t):return {**t,'status':'unknown','query_deferred':True}


async def collect(root):
    root=Path(root);base=root/'data/temporal_pilot';s={'errors':{}}
    def load(name,fn):
        try:s[name]=fn()
        except Exception as exc:s[name]=None;s['errors'][name]=type(exc).__name__
    load('mode',lambda:mode_at(root))
    def control():
        from liveclip.workflow_locks import check_control,WorkflowHeld
        try:check_control(root);return {'allowed':True}
        except WorkflowHeld as exc:return {'allowed':False,'reason':str(exc)}
    load('control',control)
    load('detector',lambda:json.loads((base/'discovery_heartbeat.json').read_text()))
    load('producer',lambda:json.loads((base/'acquisition_heartbeat.json').read_text()))
    load('sources',lambda:readonly_rows(base/'discovery.sqlite3',"SELECT sha,path,status,detail,attempts FROM observed WHERE historical=0"))
    load('tasks',lambda:[{'id':r['id'],'status':r['status'],**json.loads(r['detail'])} for r in readonly_rows(base/'tasks.sqlite3','SELECT id,status,detail FROM tasks')])
    load('disk_free',lambda:shutil.disk_usage(root).free)
    s['services']=dict(zip(('server','worker','detector','monitor'),await asyncio.gather(*(asyncio.to_thread(service_state,r) for r in ('server','worker','detector','monitor')))))
    cursor=base/'monitor/query_cursor.json'
    try:offset=int(json.loads(cursor.read_text())['offset'])
    except (OSError,ValueError,KeyError,TypeError):offset=0
    s['temporal'],tasks=await remote_state(s['tasks'],offset)
    if 'next_query_offset' in s['temporal']:atomic_json(cursor,{'offset':s['temporal']['next_query_offset']})
    if s['tasks'] is not None:s['tasks']=tasks
    return s


class Monitor:
    def __init__(self,root):
        self.root=Path(root).resolve();self.base=self.root/'data/temporal_pilot/monitor';self.base.mkdir(parents=True,exist_ok=True)
        self.path=self.base/'events.sqlite3'
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS observations(key TEXT PRIMARY KEY,signature TEXT,changed_at REAL,seen_at REAL)')
            db.execute('CREATE TABLE IF NOT EXISTS incidents(key TEXT PRIMARY KEY,severity TEXT,message TEXT,opened_at REAL,last_seen REAL,active INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,at REAL,key TEXT,kind TEXT,severity TEXT,message TEXT)')
    def db(self):
        db=sqlite3.connect(self.path,timeout=5);db.row_factory=sqlite3.Row;return db
    @contextmanager
    def lock(self):
        with (self.base/'monitor.lock').open('a') as f:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);yield
    def age(self,key,value,now):
        signature=json.dumps(value,sort_keys=True,ensure_ascii=False)
        with self.db() as db:
            row=db.execute('SELECT signature,changed_at FROM observations WHERE key=?',(key,)).fetchone()
            changed=row['changed_at'] if row and row['signature']==signature else now
            db.execute('INSERT OR REPLACE INTO observations VALUES(?,?,?,?)',(key,signature,changed,now))
        return max(0,now-changed)
    def events(self):
        with self.db() as db:return [dict(r) for r in db.execute('SELECT * FROM events ORDER BY id DESC LIMIT 100')]
    def observation(self,key):
        with self.db() as db:
            row=db.execute('SELECT changed_at,seen_at FROM observations WHERE key=?',(key,)).fetchone()
        return dict(row) if row else {}
    def reconcile(self,issues,unknown,now):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            previous={r['key']:dict(r) for r in db.execute('SELECT * FROM incidents')}
            for key,(severity,message) in issues.items():
                prior=previous.get(key);kind='opened' if not prior or not prior['active'] else 'changed'
                if not prior or not prior['active'] or (prior['severity'],prior['message'])!=(severity,message):
                    db.execute('INSERT INTO events(at,key,kind,severity,message) VALUES(?,?,?,?,?)',(now,key,kind,severity,message))
                opened=prior['opened_at'] if prior and prior['active'] else now
                db.execute('INSERT OR REPLACE INTO incidents VALUES(?,?,?,?,?,1)',(key,severity,message,opened,now))
            for key,prior in previous.items():
                if prior['active'] and key not in issues and not any(key.startswith(prefix) for prefix in unknown):
                    db.execute('UPDATE incidents SET active=0 WHERE key=?',(key,))
                    db.execute('INSERT INTO events(at,key,kind,severity,message) VALUES(?,?,?,?,?)',(now,key,'resolved',prior['severity'],prior['message']))
            return [dict(r) for r in db.execute('SELECT * FROM incidents WHERE active=1 ORDER BY opened_at,key')]

    def evaluate(self,s,now=None):
        now=time.time() if now is None else now;issues={};unknown=[]
        def alert(key,severity,message):issues[key]=(severity,message)
        mode_known=s.get('mode') in ('auto','detect','paused')
        control=s.get('control',{'allowed':True})
        control_known=isinstance(control,dict) and type(control.get('allowed')) is bool
        paused=s.get('mode')=='paused' or control_known and control['allowed'] is False
        for role in ('server','worker','detector','monitor'):
            state=s.get('services',{}).get(role,{})
            if state.get('running') is not True:alert('service/'+role,'critical',role+' 服务未运行或无法确认')
        for name in ('detector','producer'):
            beat=s.get(name);stamp=beat.get('completed_at') if isinstance(beat,dict) else None
            valid=type(stamp) in (int,float) and math.isfinite(stamp) and -30<=now-stamp<=STALE
            if not valid or beat.get('status')!='ok':
                unconnected=name=='producer' and beat is None and s.get('errors',{}).get(name) in (None,'FileNotFoundError')
                text='下载端未接入心跳，无法判断是否持续获取视频' if unconnected else name+' 心跳无法读取、异常或超过 3 分钟未更新'
                alert(name+'/heartbeat','warning' if unconnected else 'critical',text)
        remote=s.get('temporal') or {}
        if remote.get('healthy') is not True:
            alert('temporal/connection','critical','Temporal 无法连接，任务状态待确认')
            unknown.extend(['temporal/poller/','query/poller/'])
        else:
            busy=any(isinstance(t.get('activity_heartbeat'),(int,float)) and 0<=now-t['activity_heartbeat']<=30 for t in s.get('tasks') or [])
            for kind in ('workflow','activity'):
                if kind in remote.get('poller_errors',{}):
                    unknown.append('temporal/poller/'+kind)
                    alert('query/poller/'+kind,'warning',kind+' 队列查询失败，原告警待复查')
                    continue
                stamp=remote.get('pollers',{}).get(kind)
                if kind=='activity' and busy:continue
                if not isinstance(stamp,(int,float)) or not -30<=now-stamp<=STALE:
                    alert('temporal/poller/'+kind,'warning',kind+' 队列没有近期 Worker 拉取记录')
        for name in ('mode','control','sources','tasks','disk_free'):
            if name=='control' and 'control' not in s:continue
            if s.get(name) is None or name in s.get('errors',{}):
                alert('data/'+name,'warning',name+' 数据无法读取，不能当作空数据')
                if name=='sources':unknown.append('source/')
                if name=='tasks':unknown.extend(['task/','query/task/'])
                if name=='disk_free':unknown.append('disk/')
        if s.get('mode') not in ('detect','auto','paused'):alert('data/mode','critical','运行开关无效或未知')
        free=s.get('disk_free')
        if isinstance(free,(int,float)) and free<10*1024**3:alert('disk/free','critical' if free<2*1024**3 else 'warning','磁盘剩余空间不足 '+('2' if free<2*1024**3 else '10')+' GiB')
        sources=[]
        for source in s.get('sources') or []:
            row=dict(source);key='source/'+row['sha'];status=row.get('status','unknown')
            if mode_known and control_known:age=self.age(key,[status,s.get('mode'),paused],now)
            else:
                age=max(0,now-self.observation(key).get('changed_at',now));unknown.append(key+'/wait')
            row['observed_seconds']=age;sources.append(row)
            if status in ('blocked','submission_unknown'):alert(key+'/state','warning',NAMES.get(status,status)+'：'+str(row.get('detail',''))[:250])
            elif status=='waiting_handoff' and age>WAIT_WARNING:alert(key+'/wait','warning','新视频等待下载端交接已超过 30 分钟')
            elif status in ('ready','submitting','submission_waiting','stabilizing') and s.get('mode')=='auto' and control_known and not paused and age>WAIT_WARNING:alert(key+'/wait','warning','视频在 '+NAMES.get(status,status)+' 阶段停留超过 30 分钟')
        tasks=[]
        for task in s.get('tasks') or []:
            row=dict(task);key='task/'+str(row['id']);status=row.get('status','unknown')
            row['last_verified_at']=self.observation(key).get('seen_at')
            if row.get('query_deferred'):
                unknown.extend([key+'/','query/task/'+str(row['id'])]);tasks.append(row)
                alert('data/task_sampling','warning','任务较多，轮换查询；未查到的任务保留上次核实记录')
                continue
            if row.get('query_error'):
                unknown.append(key+'/');alert('query/task/'+str(row['id']),'warning','任务状态查询失败：'+str(row['query_error']));tasks.append(row);continue
            if mode_known and control_known:age=self.age(key,[status,row.get('step'),paused],now)
            else:
                age=max(0,now-self.observation(key).get('changed_at',now));unknown.extend([key+'/wait',key+'/progress'])
            row['last_verified_at']=now;row['observed_seconds']=age;tasks.append(row)
            if status in ('needs_reconciliation','failed','blocked_input','timed_out','terminated'):
                alert(key+'/state','warning',NAMES.get(status,status)+'：'+str(row.get('reason',''))[:250])
            elif status in ('running','queued','ok') and mode_known and control_known and not paused and age>RUN_WARNING:
                alert(key+'/progress','warning','任务阶段超过 35 分钟未观察到变化')
            elif status=='waiting_resource' and mode_known and control_known and not paused and age>WAIT_WARNING:
                alert(key+'/wait','warning','等待资源超过 30 分钟，检查暂停开关和共享锁')
        alerts=self.reconcile(issues,unknown,now)
        level='critical' if any(x['severity']=='critical' for x in alerts) else 'warning' if alerts else 'ok'
        result={**s,'checked_at':now,'monitor_state':'fresh','level':level,'sources':sources if s.get('sources') is not None else None,
                'effective_paused':paused,'control_known':control_known,
                'tasks':tasks if s.get('tasks') is not None else None,'alerts':alerts,'events':self.events(),
                'producer_state':'unknown' if not s.get('producer') else 'observed',
                'counts':{'sources':len(sources) if s.get('sources') is not None else None,'tasks':len(tasks) if s.get('tasks') is not None else None}}
        atomic_json(self.base/'snapshot.json',result)
        page=self.base/'index.html';temporary=page.with_suffix('.tmp');temporary.write_text(render_html(result),encoding='utf-8');temporary.replace(page)
        return result

    async def tick(self):
        with self.lock():return self.evaluate(await collect(self.root))


def read_status(root,now=None):
    p=Path(root)/'data/temporal_pilot/monitor/snapshot.json'
    try:
        value=json.loads(p.read_text());age=(time.time() if now is None else now)-value['checked_at']
        if not -30<=age<=STALE:value.update(monitor_state='stale',level='critical')
        value['snapshot_age_seconds']=age;return value
    except Exception as exc:return {'monitor_state':'unknown','level':'critical','error_type':type(exc).__name__}


def stamp(value):
    return datetime.fromtimestamp(value,ZoneInfo('Asia/Shanghai')).strftime('%m-%d %H:%M:%S') if isinstance(value,(int,float)) else '未知'


def render_html(s):
    esc=lambda value:html.escape(str(value))
    def table(headers,rows):
        return '<table><thead><tr>'+''.join('<th>'+esc(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+(''.join('<tr>'+''.join('<td>'+esc(x)+'</td>' for x in row)+'</tr>' for row in rows) or '<tr><td colspan="9">暂无记录</td></tr>')+'</tbody></table>'
    mode={'detect':'仅检测（不提交剪辑）','auto':'自动运行','paused':'安全暂停'}.get(s.get('mode'),'未知')
    if s.get('effective_paused') and s.get('mode')!='paused':mode+=' · 全局暂停/手工占用生效'
    title={'ok':'正常','warning':'有事项需要留意','critical':'发现异常，请检查'}[s['level']]
    service_rows=[[k,'运行中' if v.get('running') is True else '未运行或未知',v.get('pid') or '—'] for k,v in s.get('services',{}).items()]
    task_rows=[[r['id'],NAMES.get(r.get('status'),r.get('status')),r.get('step','—'),r.get('reason') or r.get('query_error') or ('本轮待轮换查询' if r.get('query_deferred') else '—'),stamp(r.get('last_verified_at'))] for r in s.get('tasks') or []]
    source_rows=[[Path(r['path']).name,NAMES.get(r.get('status'),r.get('status')),r.get('detail') or '—'] for r in s.get('sources') or []]
    alert_rows=[[r['severity'],r['message'],stamp(r['opened_at']),stamp(r['last_seen'])] for r in s['alerts']]
    event_rows=[[stamp(r['at']),{'opened':'发现','changed':'变化','resolved':'恢复'}.get(r['kind'],r['kind']),r['message']] for r in s['events'][:30]]
    free=s.get('disk_free');disk=f'{free/1024**3:.1f} GiB' if isinstance(free,(int,float)) else '未知'
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="60"><title>剪辑值班监控</title><style>body{margin:0;background:#f3f5f8;color:#1c2838;font:16px/1.6 system-ui,sans-serif}main{max-width:1200px;margin:auto;padding:28px}h1{margin:0}h2{font-size:20px}section,.cards>div{background:white;border-radius:12px;padding:20px;margin:16px 0;box-shadow:0 1px 4px #16243712}.cards{display:flex;gap:16px;flex-wrap:wrap}.cards>div{flex:1;min-width:180px;margin:0}.muted{color:#59677b;font-size:14px}table{border-collapse:collapse;width:100%;font-size:14px}td,th{text-align:left;border-bottom:1px solid #e7ecf2;padding:10px;word-break:break-word}th{color:#59677b}section{overflow-x:auto}.ok{color:#17734a}.warning{color:#916000}.critical{color:#b3261e}#stale{display:none;background:#ffe3e0;padding:16px;border-radius:8px}</style><main><h1>剪辑值班监控</h1>'''
    page+=f'<p class="muted">最后检查：{stamp(s["checked_at"])}（北京时间） · 每 60 秒更新 · 只读监控</p><div id="stale">监控已超过 3 分钟未更新。以下为旧记录，不能判断当前是否正常。</div>'
    page+=f'<h2 id="health" class="{s["level"]}">{title}</h2><div class="cards"><div>运行开关<br><strong>{esc(mode)}</strong></div><div>本轮可见视频 / 任务<br><strong>{esc(s["counts"]["sources"] if s["counts"]["sources"] is not None else "未知")} / {esc(s["counts"]["tasks"] if s["counts"]["tasks"] is not None else "未知")}</strong></div><div>磁盘可用<br><strong>{disk}</strong></div></div>'
    page+='<section><h2>当前提醒</h2>'+table(['级别','情况','首次发现','最近核实'],alert_rows)+'</section>'
    page+='<section><h2>服务</h2>'+table(['服务','状态','进程'],service_rows)+'</section>'
    page+='<section><h2>视频交接</h2>'+table(['视频','状态','说明'],source_rows)+'</section>'
    page+='<section><h2>剪辑任务</h2>'+table(['任务','状态','阶段','说明','最近核实'],task_rows)+'</section>'
    page+='<section><h2>最近变化</h2>'+table(['时间','事件','说明'],event_rows)+'</section>'
    page+='<p class="muted">没有新视频不代表下载端正常。未接入下载心跳时会单独提示；本页不自动重试任务、不发送外部通知。</p>'
    page+=f'''<script>const checkedAt={float(s['checked_at'])};function checkAge(){{const age=Date.now()/1000-checkedAt;if(age>180||age< -30){{document.getElementById('stale').style.display='block';const h=document.getElementById('health');h.textContent='监控状态已过期';h.className='critical';}}}}checkAge();setInterval(checkAge,1000);</script></main></html>'''
    return page


async def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path,default=ROOT);parser.add_argument('action',choices=['run','check','status']);args=parser.parse_args()
    if args.action=='status':print(json.dumps(read_status(args.root),ensure_ascii=False,indent=2));return
    monitor=Monitor(args.root)
    while True:
        start=time.monotonic()
        try:
            result=await monitor.tick();print(json.dumps({'level':result['level'],'checked_at':result['checked_at'],'alerts':len(result['alerts']),'mode':result['mode']},ensure_ascii=False),flush=True)
        except BlockingIOError:
            if args.action=='check':raise
        except Exception as exc:
            print(json.dumps({'status':'monitor_error','error_type':type(exc).__name__}),flush=True)
            if args.action=='check':raise
        if args.action=='check':return
        await asyncio.sleep(max(1,INTERVAL-(time.monotonic()-start)))

if __name__=='__main__':asyncio.run(main())
