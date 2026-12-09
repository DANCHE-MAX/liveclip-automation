import unittest
import tempfile
import json
import os
from pathlib import Path
from unittest.mock import patch
from liveclip import clip_daily_report as report


class DailyReportTests(unittest.TestCase):
    def test_top_queries_only_that_accounts_yesterday_new_clips(self):
        class API:
            def __init__(self):self.requests=[]
            def fetch(self,account,day,ids):self.requests.append((account,ids));return [],[]
        api=API();rows=[dict(account=report.ACCOUNTS[0][0],sha256='old',material_id='10',name='old',first_confirmed='2026-11-18'),
                        dict(account=report.ACCOUNTS[0][0],sha256='new',material_id='11',name='new',first_confirmed='2026-11-19')]
        with tempfile.TemporaryDirectory() as folder, patch.object(report,'registry',return_value=rows):
            result=report.collect('2026-11-19',Path(folder),api)
        self.assertEqual(api.requests,[(report.ACCOUNTS[0][0],['11'])])
        self.assertEqual(result['new_count'],1)
        self.assertEqual(result['accounts'][1]['registered_material_count'],0)
    def test_duplicate_account_configuration_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'config').mkdir()
            (root/'config/clip_daily_accounts.json').write_text(json.dumps([{'id':'1','name':'A'},{'id':'1','name':'B'}]))
            with self.assertRaises(ValueError):report.accounts(root)
    def test_unique_new_counts_first_success_across_accounts(self):
        rows = [dict(sha256='a', account='1', first_confirmed='2026-11-19'),
                dict(sha256='a', account='2', first_confirmed='2026-11-20'),
                dict(sha256='b', account='1', first_confirmed='2026-11-20')]
        self.assertEqual(report.new_count(rows, '2026-11-20'), 1)

    def test_missing_date_does_not_claim_complete_count(self):
        self.assertIsNone(report.new_count([dict(sha256='a', account='1', first_confirmed=None)], '2026-11-20'))

    def test_rank_excludes_zero_missing_and_nonconverting(self):
        rows = [dict(material_id='a', spend=20, gmv=100, orders=1),
                dict(material_id='b', spend=10, gmv=100, orders=2),
                dict(material_id='c', spend=None, gmv=100, orders=2),
                dict(material_id='d', spend=0, gmv=200, orders=1),
                dict(material_id='e', spend=20, gmv=0, orders=0)]
        self.assertEqual([r['material_id'] for r in report.rank(rows)], ['b', 'a'])

    def test_incomplete_account_never_presents_top(self):
        text = report.render({'date':'2026-11-19','new_count':3,'accounts':[
            {'name':'账号一','complete':False,'error':'api_40100','top':[dict(name='错误榜单',spend=1,gmv=100,orders=1,roi=100)]}]})
        self.assertNotIn('错误榜单', text)
        self.assertIn('待核验',text)


class ReportCredentialTests(unittest.TestCase):
    def setUp(self):
        from liveclip.api_pacing import RequestPacer
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        clock=[100.0]
        def sleep(n):clock[0]+=n
        pacer=RequestPacer(Path(folder.name)/'pace',now=lambda:clock[0],sleep=sleep)
        mock=patch.object(report,'RequestPacer',return_value=pacer)
        mock.start();self.addCleanup(mock.stop)

    def service_file(self, folder, *, app_id=None, token='test-only', code=0):
        from liveclip.qianchuan_auth import APP_ID
        path = Path(folder) / 'credential_service.py'
        path.write_text(
            f'APP_ID={app_id or APP_ID!r}\nACCESS_SERVICE="test-access"\n'
            f'def _keychain_read(service): return {token!r}\n'
            f'def _probe_account(): return {{"code":{code}}}\n'
            'def _refresh_token(): raise AssertionError("Read-only report must not refresh")\n')
        return path

    def test_configured_bridge_supports_report_queries(self):
        # A stale fixed path must not override the shared bridge configuration.
        with tempfile.TemporaryDirectory() as folder:
            path = self.service_file(folder)
            response = {'code':0, 'request_id':'request-test', 'data':{
                'page_info':{'total_number':0, 'total_page':1}, 'rows':[]}}
            with patch.dict(os.environ, {'LIVECLIP_QIANCHUAN_SERVICE':str(path)}):
                api = report.API()
            with patch.object(api, 'get', return_value=response):
                self.assertEqual(api.fetch('123', '2026-11-23', ['456']), ([], ['request-test']))

    def test_missing_or_wrong_bridge_blocks_before_keychain_use(self):
        with tempfile.TemporaryDirectory() as folder:
            wrong = self.service_file(folder, app_id='wrong-app')
            for path, error in [(Path(folder)/'missing.py', 'service_missing'),
                                (wrong, 'application_mismatch')]:
                with self.subTest(error=error), patch.dict(os.environ, {'LIVECLIP_QIANCHUAN_SERVICE':str(path)}):
                    with self.assertRaisesRegex(RuntimeError, error):
                        report.API()

    def test_empty_token_stops_report(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.service_file(folder, token='')
            with patch.dict(os.environ, {'LIVECLIP_QIANCHUAN_SERVICE':str(path)}):
                with self.assertRaisesRegex(RuntimeError, 'missing_token'):
                    report.API()

    def test_failed_probe_never_queries_or_refreshes(self):
        for code in (40102, 40001):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as folder:
                path = self.service_file(folder, code=code)
                with patch.dict(os.environ, {'LIVECLIP_QIANCHUAN_SERVICE':str(path)}):
                    api = report.API()
                with patch.object(api, 'get', side_effect=AssertionError('Must stop before report request')):
                    with self.assertRaisesRegex(RuntimeError, 'probe_'+str(code)):
                        api.fetch('123', '2026-11-23', ['456'])


if __name__ == '__main__': unittest.main()
