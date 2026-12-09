"""Bounded, read-only daily observations for every registered clip."""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import fcntl
import json
from pathlib import Path
import re
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo
from .clip_tracking import encoded, stamp
from .clip_daily_report import API as ReportAPI
from .qianchuan_auth import APP_ID
from .api_pacing import RequestPacer

REPORT='/open_api/v1.0/qianchuan/report/uni_promotion/data/get/'
VIDEO='/open_api/v1.0/qianchuan/video/get/'
LIST='/open_api/v1.0/qianchuan/uni_promotion/list/'
MEMBERS='/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/'
DETAIL='/open_api/v1.0/qianchuan/uni_promotion/ad/detail/'


def error_code(error):
    text=str(error)
    return text if re.fullmatch(r'(?:probe_|api_|http_)\d+|[a-z_]{1,80}',text) else type(error).__name__


def numeric(value):
    if value is None:return None
    if isinstance(value,bool):raise ValueError('invalid_metric')
    try:n=Decimal(str(value))
    except InvalidOperation:raise ValueError('invalid_metric') from None
    if not n.is_finite() or n<0:raise ValueError('invalid_metric')
    return str(n)


class TrackingAPI(ReportAPI):
    """Explicit GET allowlist; account probe only, never token refresh."""
    def __init__(self,deadline=None):
        super().__init__();self.deadline=deadline or time.monotonic()+240;self.last=0;self.current_account=None;self.probed_accounts=set();self.pacer=RequestPacer(priority=10)

    def health(self):
        # 8081 is the installed bridge. 8080 belongs to another application.
        req=urllib.request.Request('http://127.0.0.1:8081/health')
        with urllib.request.urlopen(req,timeout=min(10,max(.1,self.deadline-time.monotonic()))) as response:health=json.load(response)
        if health.get('ok') is not True or str(health.get('app_id'))!=APP_ID or health.get('access_token_present') is not True:
            raise RuntimeError('bridge_health_failed')

    def probe(self,account):
        if time.monotonic()+35>self.deadline:raise RuntimeError('time_budget')
        self.current_account=None
        self.probed_accounts.discard(str(account))
        self.service.ACCOUNT_ID=account
        with self.pacer.request(remaining=lambda:self.deadline-time.monotonic()-35) as slot:
            probe=self.service._probe_account();slot.result(probe);code=probe.get('code')
        if code!=0:raise RuntimeError('probe_'+str(code))
        self.current_account=str(account)
        self.probed_accounts.add(str(account))

    def get(self,path,params):
        if path not in (REPORT,VIDEO,LIST,DETAIL,MEMBERS):raise RuntimeError('readonly_endpoint_denied')
        if str(params.get('advertiser_id')) not in getattr(self,'probed_accounts',set()):raise RuntimeError('account_scope_denied')
        args={k:json.dumps(v,separators=(',',':')) if isinstance(v,(dict,list)) else str(v) for k,v in params.items()}
        req=urllib.request.Request('https://api.oceanengine.com'+path+'?'+urllib.parse.urlencode(args),headers={'Access-Token':self.token})
        try:
            with self.pacer.request(remaining=lambda:self.deadline-time.monotonic()) as slot:
                slot.describe('GET',path,'clip_tracking')
                with urllib.request.urlopen(req,timeout=min(20,max(.1,self.deadline-time.monotonic()))) as response:value=json.load(response)
                slot.result(value)
        except urllib.error.HTTPError as error:raise RuntimeError('http_'+str(error.code)) from None
        if value.get('code')!=0:raise RuntimeError('api_'+str(value.get('code')))
        if not value.get('request_id') or not isinstance(value.get('data'),dict):raise ValueError('invalid_response')
        return value

    def fetch(self,account,day,ids):
        params=dict(advertiser_id=account,data_topic='OVERALL_ROI_LIVE_MATERIAL_VIDEO',data_period='OVER_ALL_DATA',
            dimensions=['material_id','roi2_material_video_name'],
            metrics=['stat_cost_for_roi2','total_pay_order_gmv_for_roi2','total_pay_order_count_for_roi2'],
            filters=[{'field':'roi2_material_type_v3','operator':7,'values':['3']},{'field':'material_id','operator':7,'values':ids}],
            start_time=day+' 00:00:00',end_time=day+' 23:59:59',page_size=100,order_by=[])
        rows=[];requests=[];expected=None
        for page in range(1,101):
            result=self.get(REPORT,dict(params,page=page));requests.append(result['request_id']);data=result['data']
            info=data.get('page_info',{});total=info.get('total_number');pages=info.get('total_page')
            if type(total)!=int or type(pages)!=int or total<0 or not 0<=pages<=100:raise ValueError('invalid_pagination')
            if expected is not None and expected!=(total,pages):raise ValueError('changing_pagination')
            expected=(total,pages)
            if not isinstance(data.get('rows'),list):raise ValueError('missing_rows')
            for raw in data['rows']:
                flat={k:v.get('Value') for part in ('dimensions','metrics') for k,v in raw[part].items()}
                mid=str(flat.get('material_id'))
                if mid not in ids:raise ValueError('unexpected_material')
                rows.append({'material_id':mid,'spend':flat.get('stat_cost_for_roi2'),'gmv':flat.get('total_pay_order_gmv_for_roi2'),'orders':flat.get('total_pay_order_count_for_roi2')})
            if page>=max(1,pages):break
        if len(rows)!=expected[0] or len({r['material_id'] for r in rows})!=len(rows):raise ValueError('incomplete_pagination')
        return rows,requests

    def destinations(self,account,clips):
        from .post_upload import OfficialAdapter
        owner=self
        class Reads(OfficialAdapter):
            def _request(self,path,params,*,body=None):
                if body is not None:raise RuntimeError('readonly_endpoint_denied')
                return owner.get(path,params)
        reader=Reads(self.token)
        plans=reader.running_plans(account)
        details=[reader.detail(account,str(plan['id'])) for plan in plans]
        result=[]
        for clip in clips:
            # Historical material mappings remain dated evidence. Refresh only those
            # with verifiable bytes; deleted files without MD5 cannot be guessed.
            value=None
            if clip.get('md5') and not clip.get('material_id'):
                value=reader.video({'md5':clip['md5'],'videos':{account:clip['video_id']}},account)
                if not value.get('material_id'):raise ValueError('material_id_missing')
            memberships=[{'plan_id':str(d['ad_id']),'request_id':d['request_id']} for d in details if clip['video_id'] in d['ids']]
            result.append({'sha256':clip['sha256'],'video_id':clip['video_id'],
                'material_id':str(value['material_id']) if value else clip.get('material_id'),
                'tags':value.get('tags') if value else None,'library_request_id':value.get('request_id') if value else None,
                'plans':memberships,'plan_scope':'current_running_live_plans','checked_at':stamp()})
        return result


def collect(store,api,allowed_accounts,day=None,max_seconds=240):
    """day is the latest complete date; tests inject an API with no side effects."""
    day=day or datetime.now(ZoneInfo('Asia/Shanghai')).date()-timedelta(days=1)
    if day>=datetime.now(ZoneInfo('Asia/Shanghai')).date():raise ValueError('complete_day_required')
    start=time.monotonic();deadline=start+max_seconds
    lock_path=store.path.with_suffix('.collect.lock')
    with lock_path.open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return {'status':'busy'}
        with store.db() as db:
            db.execute("UPDATE runs SET status='interrupted',finished_at=? WHERE status='running'",(stamp(),))
            run_id=db.execute('INSERT INTO runs(started_at,status) VALUES(?,?)',(stamp(),'running')).lastrowid
        summary={'status':'complete','run_id':run_id,'through_day':day.isoformat(),'observations':0,'errors':[],'accounts':{}}
        def finish(status=None):
            if status:summary['status']=status
            with store.db() as db:db.execute('UPDATE runs SET finished_at=?,status=?,summary=? WHERE id=?',(stamp(),summary['status'],encoded(summary),run_id))
            return summary
        if time.monotonic()>=deadline:return finish('deferred')
        try:
            if api is None:api=TrackingAPI(deadline=deadline)
            api.health()
        except Exception as exc:
            summary['errors'].append(error_code(exc));return finish('blocked')
        jobs=[]
        account_order=list(allowed_accounts)
        if account_order:
            rotate=(run_id-1)%len(account_order)
            account_order=account_order[rotate:]+account_order[:rotate]
        for account in account_order:
            if time.monotonic()>=deadline:return finish('deferred')
            try:api.probe(account)
            except Exception as exc:
                summary['accounts'][account]={'status':'blocked','error':error_code(exc)};summary['status']='blocked';continue
            snapshot=store.snapshot();clip_index={c['sha256']:c for c in snapshot['clips']}
            dests=[dict(d,md5=clip_index.get(d['sha256'],{}).get('md5')) for d in snapshot['destinations'] if d['account']==account and d['upload_status']=='confirmed' and d['video_id']]
            try:
                for result in api.destinations(account,dests):
                    match=next((d for d in dests if d['sha256']==result.get('sha256') and d['video_id']==result.get('video_id')),None)
                    if not match:raise ValueError('destination_scope_mismatch')
                    store.evidence('platform_observation',match['sha256'],'official_api',result,account)
                    if result.get('library_request_id') and result.get('material_id'):
                        with store.db() as db:db.execute('UPDATE destinations SET material_id=?,mapping_checked_at=? WHERE account=? AND sha256=?',
                            (result['material_id'],stamp(),account,match['sha256']))
                        match['material_id']=result['material_id']
            except Exception as exc:
                code=error_code(exc);summary['accounts'][account]={'status':'destination_incomplete','error':code}
                # A blocked account or limited API never continues to metrics.
                if code.startswith(('probe_','api_','http_')) or code=='time_budget':
                    summary['status']='deferred' if code=='time_budget' else 'blocked';continue
                summary['status']='partial'
            from collections import Counter
            material_counts=Counter(d['material_id'] for d in dests if d['material_id'])
            unresolved=False
            valid=[]
            for d in dests:
                if not d['material_id'] or not d['first_confirmed']:
                    store.issue('material_or_first_date_missing',sha=d['sha256']);unresolved=True;continue
                try:first=date.fromisoformat(d['first_confirmed'])
                except ValueError:store.issue('invalid_first_date',sha=d['sha256']);continue
                if material_counts[d['material_id']]>1:
                    store.issue('material_shared_by_multiple_hashes',sha=d['sha256']);unresolved=True;continue
                valid.append((d,first))
            # Resume old gaps first, then refresh seven dates. Old completed absence
            # stays absence; success, missing metrics and not-returned all remain auditable.
            with store.db() as db:
                completed={(r['sha256'],r['day']) for r in db.execute("SELECT sha256,day FROM observations WHERE account=? AND status IN ('success','missing_metrics','not_returned')",(account,))}
            by_date={}
            for d,first in valid:
                cursor=first
                while cursor<=day:
                    if cursor>=day-timedelta(days=6) or (d['sha256'],cursor.isoformat()) not in completed:
                        by_date.setdefault(cursor.isoformat(),[]).append(d)
                    cursor+=timedelta(days=1)
            for target,items in by_date.items():
                for offset in range(0,len(items),50):jobs.append((account,target,items[offset:offset+50]))
            if account not in summary['accounts']:summary['accounts'][account]={'status':'mapping_incomplete' if unresolved else 'pending','eligible_clips':len(valid)}
            if unresolved:summary['status']='partial'
        # Reserve priority for recent dates across accounts, rotating account order
        # between runs; fill old gaps after the revision window.
        cutoff=(day-timedelta(days=6)).isoformat()
        jobs.sort(key=lambda job:(0 if job[1]>=cutoff else 1,
            -date.fromisoformat(job[1]).toordinal() if job[1]>=cutoff else date.fromisoformat(job[1]).toordinal(),
            account_order.index(job[0])))
        failed_accounts=set()
        for account,target,batch in jobs:
            if account in failed_accounts:continue
            if time.monotonic()>=deadline:return finish('deferred')
            ids=[d['material_id'] for d in batch];requests=[]
            try:
                rows,requests=api.fetch(account,target,ids)
                if not requests:raise ValueError('request_evidence_missing')
                indexed={str(r['material_id']):r for r in rows}
                if len(indexed)!=len(rows) or not set(indexed).issubset(ids):raise ValueError('unexpected_material')
                prepared=[]
                for d in batch:
                    row=indexed.get(d['material_id'])
                    metrics=[numeric(row.get(k)) for k in ('spend','gmv','orders')] if row else [None]*3
                    if metrics[2] is not None and Decimal(metrics[2])!=Decimal(metrics[2]).to_integral_value():raise ValueError('invalid_orders')
                    status='not_returned' if row is None else ('missing_metrics' if None in metrics else 'success')
                    prepared.append((run_id,account,d['sha256'],target,status,*metrics,encoded(requests),None,stamp()))
                with store.db() as db:db.executemany('INSERT INTO observations(run_id,account,sha256,day,status,spend,gmv,orders,request_ids,error,collected_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',prepared)
                summary['observations']+=len(prepared)
            except Exception as exc:
                code=error_code(exc)
                with store.db() as db:
                    for d in batch:db.execute('INSERT INTO observations(run_id,account,sha256,day,status,request_ids,error,collected_at) VALUES(?,?,?,?,?,?,?,?)',
                        (run_id,account,d['sha256'],target,'failed',encoded([]),code,stamp()))
                summary['accounts'][account]={'status':'failed','error':code};summary['status']='deferred' if code=='time_budget' else 'partial';failed_accounts.add(account)
        for status in summary['accounts'].values():
            if status['status']=='pending':status['status']='complete'
        return finish()
