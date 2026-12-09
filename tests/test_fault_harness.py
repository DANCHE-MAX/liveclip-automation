import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class FaultHarnessTests(unittest.TestCase):
    def test_fault_is_a_real_process_kill_and_only_fires_once(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            code='from tests.fault_fixture import Fault; from pathlib import Path; Fault(Path(%r),"point").hit("point")' % d
            first=subprocess.run([sys.executable,'-c',code],capture_output=True)
            self.assertEqual(first.returncode,-9)
            marker=json.loads((root/'fault_hit.json').read_text())
            self.assertEqual(marker['point'],'point')
            second=subprocess.run([sys.executable,'-c',code],capture_output=True)
            self.assertEqual(second.returncode,0)

    def test_fake_gateway_counts_repeated_requests_without_network(self):
        from tests.fault_fixture import Gateway, Fault
        import urllib.request
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);gateway=Gateway(root,Fault(root,'none'))
            request=urllib.request.Request('https://invalid.local',data=json.dumps({'input':[{'content':[{'type':'input_text','text':'test'}]}]}).encode())
            a=json.load(gateway(request,timeout=1));b=json.load(gateway(request,timeout=1))
            self.assertEqual(a['status'],'completed');self.assertEqual(a['model'],b['model'])
            self.assertEqual(gateway.counts(),{'select':2})

    def test_unknown_request_is_recorded_before_process_kill(self):
        with tempfile.TemporaryDirectory() as d:
            code='''from tests.fault_fixture import Gateway,Fault
from pathlib import Path
import urllib.request,json
r=Path(%r)
g=Gateway(r,Fault(r,'request_unknown'))
g(urllib.request.Request('https://invalid.local',data=json.dumps({'input':[{'content':[{'type':'input_audio'}]}]}).encode()),1)
''' % d
            result=subprocess.run([sys.executable,'-c',code],capture_output=True)
            self.assertEqual(result.returncode,-9)
            from tests.fault_fixture import Gateway,Fault
            self.assertEqual(Gateway(Path(d),Fault(Path(d),'none')).counts(),{'asr':1})

    def test_run_directory_is_outside_production_output_scanners(self):
        from tests.temporal_fault_check import new_run_directory, ROOT
        import shutil
        root=new_run_directory()
        self.addCleanup(lambda:shutil.rmtree(root))
        self.assertFalse(root.is_relative_to(ROOT/'outputs'))
        self.assertTrue(root.is_relative_to(ROOT/'.test-artifacts'))

    def test_blockage_requires_the_expected_stage_and_cause(self):
        from tests.temporal_fault_check import assert_expected_blockage
        for case,step,reason in [('request_unknown','semantic','Paid request requires reconciliation'),('draft_unverified','export','Uncertain publication/render'),('published_unregistered','export','Unknown publication date/outcome')]:
            assert_expected_blockage(case,{'status':'needs_reconciliation','step':step,'reason':reason})
            with self.assertRaises(AssertionError):assert_expected_blockage(case,{'status':'needs_reconciliation','step':step,'reason':'PermissionError'})
            with self.assertRaises(AssertionError):assert_expected_blockage(case,{'status':'needs_reconciliation','step':'admit','reason':reason})

    def test_shared_lock_probe_cannot_pass_while_lease_is_held(self):
        from tests.temporal_fault_check import assert_lock_released
        from liveclip.workflow_locks import hold_resources
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with hold_resources(root,['clipping'],'test-holder'):
                with self.assertRaises(BlockingIOError):assert_lock_released(root)
            self.assertEqual(assert_lock_released(root)['resources'],['clipping'])

    def test_effect_audit_counts_repeated_publish_and_quota_attempts(self):
        from tests.fault_fixture import record_effect
        from tests.temporal_fault_check import effects
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for _ in range(2):record_effect(root,'publish');record_effect(root,'quota_complete')
            observed=effects(root)
            self.assertEqual(observed['publish_attempts'],2)
            self.assertEqual(observed['quota_complete_attempts'],2)
