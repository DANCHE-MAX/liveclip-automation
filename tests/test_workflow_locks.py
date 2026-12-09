import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from liveclip.workflow_locks import hold_resources, WorkflowHeld


class WorkflowLocksTests(unittest.TestCase):
    def test_background_clipping_and_delivery_can_coexist(self):
        with tempfile.TemporaryDirectory() as d:
            with hold_resources(d, ['clipping'], 'clip'):
                with hold_resources(d, ['delivery', 'desktop'], 'send'):
                    from liveclip.delivery_recovery import plan
                    self.assertEqual(plan(d)['status'], 'ready')

    def test_same_resource_exclusive_and_released(self):
        with tempfile.TemporaryDirectory() as d:
            with hold_resources(d, ['desktop'], 'first'):
                p = subprocess.run([sys.executable, '-m', 'liveclip.workflow_locks', '--root', d,
                                    '--owner', 'second', '--resource', 'desktop'],
                                   input='\n', text=True, capture_output=True)
                self.assertEqual(p.returncode, 3, p.stderr)
            with hold_resources(d, ['desktop'], 'third'):
                pass

    def test_batch_lock_compatible_with_existing_sender(self):
        import fcntl
        with tempfile.TemporaryDirectory() as d:
            batch = Path(d)/'outputs/reviewed_delivery/batches/abc'
            batch.mkdir(parents=True)
            (batch/'delivery_state.json').write_text('{}')
            with (batch/'.paired_delivery.lock').open('a') as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(BlockingIOError):
                    with hold_resources(d, ['delivery'], 'sender', batch/'delivery_state.json'):
                        pass
            with hold_resources(d, ['delivery'], 'sender', batch/'delivery_state.json'):
                pass

    def test_hold_pause_and_legacy_lease_still_block(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'outputs/control_state.json'; p.parent.mkdir()
            for state in [{'workflow_hold': True}, {'status': 'paused_by_user'},
                          {'manual_run_in_progress': True, 'manual_run_lease_until': '2099-01-01T00:00:00+00:00'},
                          {'manual_run_in_progress': True, 'manual_run_lease_until': 'bad'},
                          {'manual_run_in_progress': True}]:
                p.write_text(json.dumps(state))
                with self.assertRaises(WorkflowHeld):
                    with hold_resources(d, ['desktop'], 'worker'):
                        pass

    def test_partial_acquisition_releases_resources(self):
        with tempfile.TemporaryDirectory() as d:
            with hold_resources(d, ['desktop'], 'first'):
                with self.assertRaises(BlockingIOError):
                    with hold_resources(d, ['delivery', 'desktop'], 'second'):
                        pass
                with hold_resources(d, ['delivery'], 'third'):
                    pass

    def test_invalid_resource_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                with hold_resources(d, ['../escape'], 'worker'):
                    pass

    def test_process_exit_releases_kernel_lock(self):
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.Popen([sys.executable, '-m', 'liveclip.workflow_locks', '--root', d,
                                  '--owner', 'child', '--resource', 'desktop'],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            try:
                self.assertEqual(json.loads(p.stdout.readline())['status'], 'acquired')
                with self.assertRaises(BlockingIOError):
                    with hold_resources(d, ['desktop'], 'parent'):
                        pass
                p.terminate(); p.wait(timeout=5)
                with hold_resources(d, ['desktop'], 'parent'):
                    pass
            finally:
                if p.poll() is None:
                    p.kill(); p.wait(timeout=5)
                p.stdin.close(); p.stdout.close()

    def test_distinct_batches_can_be_locked_independently(self):
        with tempfile.TemporaryDirectory() as d:
            states = []
            for name in ('a', 'b'):
                p = Path(d)/'outputs/reviewed_delivery/batches'/name/'delivery_state.json'
                p.parent.mkdir(parents=True); p.write_text('{}'); states.append(p)
            with hold_resources(d, ['clipping'], 'producer', states[0]):
                with hold_resources(d, ['delivery'], 'sender', states[1]):
                    pass

    def test_acquisition_and_clipping_coexist_but_acquisition_is_exclusive(self):
        with tempfile.TemporaryDirectory() as d:
            with hold_resources(d,['acquisition'],'download'):
                with hold_resources(d,['clipping'],'clip'):
                    with self.assertRaises(BlockingIOError):
                        with hold_resources(d,['acquisition'],'second-download'):pass

    def test_desktop_remains_shared_between_download_and_delivery(self):
        with tempfile.TemporaryDirectory() as d:
            with hold_resources(d,['acquisition','desktop'],'download'):
                with hold_resources(d,['clipping'],'clip'):pass
                with self.assertRaises(BlockingIOError):
                    with hold_resources(d,['delivery','desktop'],'send'):pass

    def test_global_pause_still_blocks_both_roles(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'outputs/control_state.json';p.parent.mkdir();p.write_text(json.dumps({'workflow_hold':True}))
            for role in ('acquisition','clipping'):
                with self.subTest(role=role),self.assertRaises(WorkflowHeld):
                    with hold_resources(d,[role],'paused'):pass
