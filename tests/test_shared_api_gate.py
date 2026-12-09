import json
from pathlib import Path
import tempfile
import unittest

class SharedGateTests(unittest.TestCase):
    def test_different_apps_still_share_five_second_global_lane(self):
        from liveclip.shared_api_gate import SharedGate
        with tempfile.TemporaryDirectory() as tmp:
            clock=[100.0]
            def sleep(n):clock[0]+=n
            a=SharedGate(tmp,'a',clock=lambda:clock[0],sleep=sleep)
            b=SharedGate(tmp,'b',clock=lambda:clock[0],sleep=sleep)
            with a.request():clock[0]+=3
            with b.request():self.assertEqual(clock[0],108)

    def test_cooldown_from_one_client_is_seen_by_same_app_not_other_app(self):
        from liveclip.shared_api_gate import SharedGate
        with tempfile.TemporaryDirectory() as tmp:
            clock=[100.0]
            def sleep(n):clock[0]+=n
            a=SharedGate(tmp,'a',clock=lambda:clock[0],sleep=sleep)
            with a.request() as slot:slot.result({'code':40100})
            b=SharedGate(tmp,'b',clock=lambda:clock[0],sleep=sleep)
            with b.request():self.assertEqual(clock[0],105)
            with SharedGate(tmp,'a',clock=lambda:clock[0],sleep=sleep).request():self.assertEqual(clock[0],130)

    def test_success_does_not_shorten_external_cooldown(self):
        from liveclip.shared_api_gate import SharedGate
        with tempfile.TemporaryDirectory() as tmp:
            clock=[100.0]
            def sleep(n):clock[0]+=n
            gate=SharedGate(tmp,'a',clock=lambda:clock[0],sleep=sleep)
            with gate.request() as slot:
                gate.defer_until(180)
                slot.result({'code':0})
            with gate.request():self.assertEqual(clock[0],180)

    def test_budget_does_not_enter_request_during_cooldown(self):
        from liveclip.shared_api_gate import SharedGate
        with tempfile.TemporaryDirectory() as tmp:
            clock=[100.0]
            gate=SharedGate(tmp,'a',clock=lambda:clock[0],sleep=lambda n:clock.__setitem__(0,clock[0]+n))
            with gate.request() as slot:slot.result({'code':429})
            with self.assertRaisesRegex(RuntimeError,'time_budget'):
                with gate.request(remaining=lambda:10):self.fail('must not execute')

    def test_priority_ages_bulk_work_without_skipping_other_app_cooldown(self):
        from liveclip.shared_api_gate import SharedGate,_save
        import os
        with tempfile.TemporaryDirectory() as tmp:
            gate=SharedGate(tmp,'a',clock=lambda:100)
            gate._prepare()
            other=SharedGate(tmp,'b',clock=lambda:100)
            for name,scope,priority,created in [('bulk',gate.scope,10,90),('monitor',other.scope,0,99)]:
                _save(Path(tmp)/'waiting'/(name+'.json'),{'pid':os.getpid(),'scope':scope,'priority':priority,'created_at':created})
            self.assertEqual(gate._eligible(100),'monitor.json')
            _save(Path(tmp)/'waiting/bulk.json',{'pid':os.getpid(),'scope':gate.scope,'priority':10,'created_at':30})
            self.assertEqual(gate._eligible(100),'bulk.json')
            _save(Path(tmp)/'apps'/(gate.scope+'.json'),{'cooldown_until':180,'failures':1})
            self.assertEqual(gate._eligible(100),'monitor.json')

    def test_nested_identical_runtime_modules_do_not_deadlock(self):
        import importlib.util
        from liveclip.shared_api_gate import SharedGate
        path=Path(__file__).resolve().parents[1]/'liveclip/shared_api_gate.py'
        spec=importlib.util.spec_from_file_location('gate_second_copy',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            first=SharedGate(tmp,'a');second=module.SharedGate(tmp,'a');calls=[]
            with first.request():second.run(lambda:(calls.append(1) or {'code':0}))
            self.assertEqual(calls,[1])

    @unittest.skipUnless((Path.home()/'Library/Application Support/CANOTWAIT/QianchuanAgent/agent/request_gate.py').is_file(), 'External QianchuanAgent bridge is not installed')
    def test_agent_adapter_and_clip_gate_share_cooldown_and_migrate_old_wait(self):
        import sys,hashlib
        agent=Path.home()/'Library/Application Support/CANOTWAIT/QianchuanAgent'
        sys.path.insert(0,str(agent))
        try:from agent import request_gate
        finally:sys.path.pop(0)
        from liveclip.shared_api_gate import SharedGate
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);root=base/'shared';clock=[100.0]
            def sleep(n):clock[0]+=n
            env={'_QC_ENV_PATH':str(base/'config/.env'),'QC_APP_ID':'a'}
            old=base/'data/qianchuan/request_gate'/(hashlib.sha256(b'a').hexdigest()[:20]+'.json')
            old.parent.mkdir(parents=True);old.write_text(json.dumps({'next':120,'failures':1}))
            calls=[]
            request_gate.run(env,lambda:(calls.append(clock[0]) or {'code':40100}),clock=lambda:clock[0],sleep=sleep,root=root)
            self.assertEqual(calls,[120])
            with SharedGate(root,'a',clock=lambda:clock[0],sleep=sleep).request():self.assertEqual(clock[0],150)

    def test_wrapped_http_429_cools_the_application(self):
        from liveclip.shared_api_gate import SharedGate
        class WrappedError(ValueError):http_status=429
        with tempfile.TemporaryDirectory() as tmp:
            clock=[100.0]
            def sleep(n):clock[0]+=n
            gate=SharedGate(tmp,'a',clock=lambda:clock[0],sleep=sleep)
            with self.assertRaises(WrappedError):
                with gate.request():raise WrappedError()
            with gate.request():self.assertEqual(clock[0],130)

    def test_runtime_policy_lowers_frequency_without_shortening_existing_cooldown(self):
        from liveclip.shared_api_gate import SharedGate
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);clock=[100.0]
            def sleep(n):clock[0]+=n
            (root/'policy.json').write_text(json.dumps({'format':1,'interval_seconds':10,'cooldown_base_seconds':60,'cooldown_cap_seconds':600}))
            gate=SharedGate(root,'a',clock=lambda:clock[0],sleep=sleep)
            with gate.request() as slot:slot.result({'code':40100})
            with SharedGate(root,'b',clock=lambda:clock[0],sleep=sleep).request():self.assertEqual(clock[0],110)
            with gate.request():self.assertEqual(clock[0],160)

    def test_audit_keeps_request_path_timing_version_and_result_without_tokens(self):
        from liveclip.shared_api_gate import SharedGate
        with tempfile.TemporaryDirectory() as tmp:
            gate=SharedGate(tmp,'a',clock=lambda:100)
            with gate.request() as slot:
                slot.describe('GET','/open_api/v1.0/qianchuan/video/get/','clip_post_upload')
                slot.result({'code':40100,'request_id':'req-test','access_token':'do-not-save'})
            files=list((Path(tmp)/'audit').glob('*.jsonl'))
            self.assertTrue(files)
            text=files[0].read_text();self.assertNotIn('do-not-save',text)
            records=[json.loads(l) for l in text.splitlines()]
            finish=records[-1]
            self.assertEqual(finish['api_code'],40100)
            self.assertEqual(finish['endpoint'],'/open_api/v1.0/qianchuan/video/get/')
            self.assertIn('gate_version',finish)
            self.assertEqual(finish['started_at'],100)

    def test_finish_audit_failure_does_not_discard_confirmed_api_result(self):
        from liveclip.shared_api_gate import SharedGate
        from unittest.mock import patch
        import io
        with tempfile.TemporaryDirectory() as tmp:
            gate=SharedGate(tmp,'a');original=gate._audit
            def audit(event,*args):
                if event=='finish':raise PermissionError('fixture')
                return original(event,*args)
            with patch.object(gate,'_audit',side_effect=audit),patch('sys.stderr',new_callable=io.StringIO) as log:
                self.assertEqual(gate.run(lambda:{'code':0,'data':{'value':'confirmed'}}),{'code':0,'data':{'value':'confirmed'}})
                self.assertIn('pacing_audit_failed',log.getvalue())
