from pathlib import Path
import tempfile
import unittest


class PacingTests(unittest.TestCase):
    def test_separate_clients_wait_five_seconds_after_previous_request_ends(self):
        from liveclip.api_pacing import RequestPacer
        with tempfile.TemporaryDirectory() as tmp:
            clock=[100.0];sleeps=[]
            def sleep(n):sleeps.append(n);clock[0]+=n
            first=RequestPacer(Path(tmp)/'pace',now=lambda:clock[0],sleep=sleep)
            second=RequestPacer(Path(tmp)/'pace',now=lambda:clock[0],sleep=sleep)
            with first.request():clock[0]+=3
            with second.request():self.assertEqual(clock[0],108)
            self.assertEqual(sum(sleeps),5)

    def test_failed_request_still_reserves_the_gap(self):
        from liveclip.api_pacing import RequestPacer
        with tempfile.TemporaryDirectory() as tmp:
            clock=[100.0]
            def sleep(n):clock[0]+=n
            pace=RequestPacer(Path(tmp)/'pace',now=lambda:clock[0],sleep=sleep)
            with self.assertRaises(TimeoutError):
                with pace.request():raise TimeoutError()
            with pace.request():self.assertGreaterEqual(clock[0],105)

    def test_short_budget_defers_without_sending_request(self):
        from liveclip.api_pacing import RequestPacer
        with tempfile.TemporaryDirectory() as tmp:
            clock=[100.0]
            pace=RequestPacer(Path(tmp)/'pace',now=lambda:clock[0],sleep=lambda _:self.fail('must not wait past budget'))
            with pace.request():pass
            with self.assertRaisesRegex(RuntimeError,'time_budget'):
                with pace.request(remaining=lambda:2):self.fail('must not enter request')

    def test_invalid_existing_state_does_not_reset_the_limiter(self):
        from liveclip.api_pacing import RequestPacer
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'pace';path.write_text('corrupted')
            with self.assertRaisesRegex(RuntimeError,'pacing_state_invalid'):
                with RequestPacer(path).request():self.fail('must stop')

    def test_waiting_for_another_client_respects_collection_budget(self):
        import fcntl
        from liveclip.api_pacing import RequestPacer
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'pace'
            pace=RequestPacer(path);pace.gate._prepare()
            with (pace.gate.root/'lane.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with self.assertRaisesRegex(RuntimeError,'time_budget'):
                    with pace.request(remaining=lambda:0):self.fail('must not enter')

    def test_uploader_http_queries_use_the_same_lane_as_the_collector(self):
        import io,json,runpy,shutil,urllib.request
        from unittest.mock import patch
        from liveclip.api_pacing import RequestPacer
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'scripts').mkdir()
            source=Path(__file__).resolve().parents[1]/'scripts/upload_reviewed_library.py'
            target=root/'scripts/upload_reviewed_library.py';shutil.copyfile(source,target)
            module=runpy.run_path(str(target),run_name='test_uploader')
            http=module['http_json'];clock=[100.0];calls=[]
            def sleep(n):clock[0]+=n
            lane=root/'pace'
            http.__globals__['PACING']=RequestPacer(lane,now=lambda:clock[0],sleep=sleep)
            with RequestPacer(lane,now=lambda:clock[0],sleep=sleep).request():pass
            def response(*a,**k):
                calls.append(clock[0]);return io.BytesIO(json.dumps({'code':0}).encode())
            with patch('urllib.request.urlopen',side_effect=response):
                self.assertEqual(http(urllib.request.Request('https://example.com/test')),{'code':0})
            self.assertEqual(calls,[105.0])

    def test_uploader_account_probes_are_also_spaced(self):
        from liveclip.api_pacing import RequestPacer
        from liveclip.qianchuan_auth import verified_token,APP_ID
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            clock=[100.0];calls=[]
            def sleep(n):clock[0]+=n
            module=SimpleNamespace(APP_ID=APP_ID,ACCESS_SERVICE='test',_keychain_read=lambda _:'test-only')
            def probe():calls.append(clock[0]);return {'code':0}
            module._probe_account=probe
            self.assertEqual(verified_token(module,['a','b'],pacer=RequestPacer(Path(tmp)/'pace',now=lambda:clock[0],sleep=sleep)),'test-only')
            self.assertEqual(calls,[100.0,105.0])
