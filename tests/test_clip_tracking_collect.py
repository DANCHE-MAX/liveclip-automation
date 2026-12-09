from datetime import date
import hashlib
from pathlib import Path
import tempfile
import unittest
from liveclip.clip_tracking import TrackingStore


class CollectionTests(unittest.TestCase):
    def setup_store(self,root):
        store=TrackingStore(root/'data/clip_tracking/ledger.sqlite3');sha=hashlib.sha256(b'v').hexdigest()
        store.add_clip(sha,None)
        with store.db() as db:db.execute('INSERT INTO destinations(account,sha256,video_id,upload_status,material_id,first_confirmed) VALUES(?,?,?,?,?,?)',('1',sha,'v','confirmed','m','2026-11-15'))
        return store,sha

    def test_old_clip_daily_revisions_preserve_zeros_and_missing(self):
        from liveclip.clip_tracking_collect import collect
        class API:
            def health(self):return None
            def probe(self,account):return None
            def destinations(self,account,clips):return []
            def fetch(self,account,day,ids):return ([{'material_id':'m','spend':0,'gmv':0,'orders':0}],['r'])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);store,sha=self.setup_store(root)
            collect(store,API(),['1'],day=date(2026,11,23))
            v=store.snapshot();self.assertEqual(len(v['observations']),9)
            self.assertEqual({o['status'] for o in v['observations']},{'success'})
            self.assertEqual(v['observations'][0]['spend'],'0')
            class Empty(API):
                def fetch(self,*args):return [],['r2']
            collect(store,Empty(),['1'],day=date(2026,11,23))
            obs=store.snapshot()['observations'];self.assertGreater(len(obs),9)
            self.assertIn('not_returned',{o['status'] for o in obs})
            self.assertEqual(len([o for o in obs if o['status']=='success']),9)

    def test_probe_failure_preserves_previous_success_and_never_reads(self):
        from liveclip.clip_tracking_collect import collect
        class API:
            def health(self):pass
            def probe(self,a):raise RuntimeError('probe_40102')
            def destinations(self,*a):raise AssertionError('no reads')
            def fetch(self,*a):raise AssertionError('no reads')
        with tempfile.TemporaryDirectory() as tmp:
            store,sha=self.setup_store(Path(tmp));result=collect(store,API(),['1'],day=date(2026,11,23))
            self.assertEqual(result['status'],'blocked')
            self.assertEqual(store.snapshot()['observations'],[])
            self.assertEqual(store.snapshot()['runs'][-1]['status'],'blocked')

    def test_bad_scope_or_nonfinite_metrics_do_not_publish_success(self):
        from liveclip.clip_tracking_collect import collect
        class API:
            def health(self):pass
            def probe(self,a):pass
            def destinations(self,*a):return []
            def fetch(self,*a):return [{'material_id':'other','spend':1,'gmv':2,'orders':1}],['r']
        with tempfile.TemporaryDirectory() as tmp:
            store,_=self.setup_store(Path(tmp));collect(store,API(),['1'],day=date(2026,11,23))
            self.assertNotIn('success',{o['status'] for o in store.snapshot()['observations']})
        class Nonfinite(API):
            def fetch(self,*a):return [{'material_id':'m','spend':float('nan'),'gmv':2,'orders':1}],['r']
        with tempfile.TemporaryDirectory() as tmp:
            store,_=self.setup_store(Path(tmp));collect(store,Nonfinite(),['1'],day=date(2026,11,23))
            self.assertNotIn('success',{o['status'] for o in store.snapshot()['observations']})

    def test_budget_retains_unfinished_dates_for_resume(self):
        from liveclip.clip_tracking_collect import collect
        class API:
            def health(self):pass
            def probe(self,a):pass
            def destinations(self,*a):return []
            def fetch(self,*a):return [{'material_id':'m','spend':1,'gmv':2,'orders':1}],['r']
        with tempfile.TemporaryDirectory() as tmp:
            store,_=self.setup_store(Path(tmp))
            result=collect(store,API(),['1'],day=date(2026,11,23),max_seconds=0)
            self.assertEqual(result['status'],'deferred')
            self.assertEqual(store.snapshot()['observations'],[])
            collect(store,API(),['1'],day=date(2026,11,23))
            self.assertEqual(len(store.snapshot()['observations']),9)

class AdapterTests(unittest.TestCase):
    def adapter(self):
        from liveclip.clip_tracking_collect import TrackingAPI
        api=TrackingAPI.__new__(TrackingAPI)
        from liveclip.api_pacing import RequestPacer
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        clock=[100.0]
        def sleep(n):clock[0]+=n
        api.pacer=RequestPacer(Path(folder.name)/'pace',now=lambda:clock[0],sleep=sleep)
        return api

    def test_duplicate_or_truncated_pages_are_rejected(self):
        from unittest.mock import patch
        from liveclip.clip_tracking_collect import TrackingAPI
        api=self.adapter()
        row={'dimensions':{'material_id':{'Value':'m'}},'metrics':{'stat_cost_for_roi2':{'Value':'0'},'total_pay_order_gmv_for_roi2':{'Value':'0'},'total_pay_order_count_for_roi2':{'Value':'0'}}}
        for total,rows in [(2,[row]),(2,[row,row])]:
            response={'request_id':'r','data':{'page_info':{'total_number':total,'total_page':1},'rows':rows}}
            with self.subTest(total=total,rows=len(rows)),patch.object(api,'get',return_value=response):
                with self.assertRaises(ValueError):api.fetch('1','2026-11-23',['m'])

    def test_all_write_paths_are_denied_before_network(self):
        api=self.adapter()
        with self.assertRaisesRegex(RuntimeError,'readonly_endpoint_denied'):
            api.get('/open_api/v1.0/qianchuan/uni_promotion/ad/material/add/',{})

    def test_concurrent_worker_returns_busy_without_api_calls(self):
        import fcntl
        from liveclip.clip_tracking_collect import collect
        with tempfile.TemporaryDirectory() as tmp:
            store=TrackingStore(Path(tmp)/'tracking.sqlite3')
            with store.path.with_suffix('.collect.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                self.assertEqual(collect(store,None,[])['status'],'busy')

    def test_current_day_is_never_collected_as_complete(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from liveclip.clip_tracking_collect import collect
        with tempfile.TemporaryDirectory() as tmp:
            store=TrackingStore(Path(tmp)/'tracking.sqlite3')
            with self.assertRaisesRegex(ValueError,'complete_day_required'):
                collect(store,None,[],day=datetime.now(ZoneInfo('Asia/Shanghai')).date())

    def test_running_plan_material_reads_are_allowed_without_write_endpoints(self):
        from unittest.mock import patch
        import io,json,time
        from liveclip.clip_tracking_collect import TrackingAPI
        api=self.adapter();api.deadline=time.monotonic()+60;api.last=0;api.token='test-only';api.current_account='1';api.probed_accounts={'1'}
        payload=io.BytesIO(json.dumps({'code':0,'request_id':'r','data':{}}).encode())
        with patch('urllib.request.urlopen',return_value=payload):
            result=api.get('/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/',{'advertiser_id':'1'})
        self.assertEqual(result['request_id'],'r')

    def test_latest_dates_are_collected_before_old_backfill(self):
        from liveclip.clip_tracking_collect import collect
        class API:
            def health(self):pass
            def probe(self,a):pass
            def destinations(self,*a):return []
            def fetch(self,*a):return [{'material_id':'m','spend':0,'gmv':0,'orders':0}],['r']
        with tempfile.TemporaryDirectory() as tmp:
            store=TrackingStore(Path(tmp)/'tracking.sqlite3');sha='a'*64;store.add_clip(sha,None)
            with store.db() as db:db.execute('INSERT INTO destinations(account,sha256,video_id,upload_status,material_id,first_confirmed) VALUES(?,?,?,?,?,?)',('1',sha,'v','confirmed','m','2026-11-01'))
            collect(store,API(),['1'],day=date(2026,11,23))
            self.assertEqual(store.snapshot()['observations'][0]['day'],'2026-11-23')

    def test_reads_must_match_successfully_probed_account(self):
        from liveclip.clip_tracking_collect import VIDEO
        api=self.adapter();api.current_account='1';api.probed_accounts={'1'}
        with self.assertRaisesRegex(RuntimeError,'account_scope_denied'):
            api.get(VIDEO,{'advertiser_id':'2'})

    def test_shared_material_is_not_arbitrarily_assigned_to_one_hash(self):
        from liveclip.clip_tracking_collect import collect
        class API:
            def health(self):pass
            def probe(self,a):pass
            def destinations(self,*a):return []
            def fetch(self,*a):raise AssertionError('ambiguous mapping must not be queried')
        with tempfile.TemporaryDirectory() as tmp:
            store=TrackingStore(Path(tmp)/'tracking.sqlite3')
            for sha in ('a'*64,'b'*64):
                store.add_clip(sha,None)
                with store.db() as db:db.execute('INSERT INTO destinations(account,sha256,video_id,upload_status,material_id,first_confirmed) VALUES(?,?,?,?,?,?)',('1',sha,'v','confirmed','m','2026-11-20'))
            collect(store,API(),['1'],day=date(2026,11,23))
            self.assertEqual(store.snapshot()['observations'],[])

    def test_multiple_successful_probes_remain_readable_after_preparation(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from liveclip.clip_tracking_collect import TrackingAPI
        import io,json,time
        api=self.adapter();api.deadline=time.monotonic()+90;api.last=0;api.token='test-only'
        api.current_account=None;api.probed_accounts=set()
        api.service=SimpleNamespace(_probe_account=lambda:{'code':0})
        api.probe('1');api.probe('2')
        payload={'code':0,'request_id':'r','data':{'page_info':{'total_number':0,'total_page':1},'rows':[]}}
        with patch('urllib.request.urlopen',side_effect=lambda *a,**k:io.BytesIO(json.dumps(payload).encode())),patch('time.sleep'):
            self.assertEqual(api.fetch('1','2026-11-23',['m']),([],['r']))
            self.assertEqual(api.fetch('2','2026-11-23',['m']),([],['r']))

    def test_two_account_queries_share_five_second_pacer(self):
        from unittest.mock import patch
        from liveclip.api_pacing import RequestPacer
        import io,json,time
        clock=[100.0]
        def sleep(n):clock[0]+=n
        with tempfile.TemporaryDirectory() as tmp:
            api=self.adapter();api.deadline=time.monotonic()+60;api.last=0;api.token='test-only';api.probed_accounts={'1','2'}
            api.pacer=RequestPacer(Path(tmp)/'pace',now=lambda:clock[0],sleep=sleep)
            calls=[]
            def response(*a,**k):
                calls.append(clock[0]);return io.BytesIO(json.dumps({'code':0,'request_id':'r','data':{}}).encode())
            with patch('urllib.request.urlopen',side_effect=response),patch('time.sleep'):
                api.get('/open_api/v1.0/qianchuan/video/get/',{'advertiser_id':'1'})
                api.get('/open_api/v1.0/qianchuan/video/get/',{'advertiser_id':'2'})
            self.assertGreaterEqual(calls[1]-calls[0],5)

    def test_probe_reserve_is_kept_after_waiting_for_lane(self):
        from unittest.mock import patch
        from liveclip.api_pacing import RequestPacer
        from types import SimpleNamespace
        clock=[100.0]
        def sleep(n):clock[0]+=n
        with tempfile.TemporaryDirectory() as tmp:
            api=self.adapter();api.deadline=137;api.probed_accounts=set()
            api.pacer=RequestPacer(Path(tmp)/'pace',now=lambda:clock[0],sleep=sleep)
            api.service=SimpleNamespace(_probe_account=lambda:self.fail('must not start a probe without its time reserve'))
            with api.pacer.request():pass
            with patch('time.monotonic',side_effect=lambda:clock[0]):
                with self.assertRaisesRegex(RuntimeError,'time_budget'):api.probe('1')
