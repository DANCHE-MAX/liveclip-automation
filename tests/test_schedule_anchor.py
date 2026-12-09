import json,tempfile,unittest
from pathlib import Path


class ScheduleAnchorTests(unittest.TestCase):
    def state(self,root):
        p=root/'schedule.json';p.write_text(json.dumps({'automation_id':'automation-3',
          'first_slot_bjt':'2026-12-02T15:00:00+08:00','next_slot_bjt':'2026-12-02T15:00:00+08:00','claims':{}}));return p

    def test_early_replay_does_not_start_or_consume_slot(self):
        from liveclip.schedule_anchor import resolve_slot
        with tempfile.TemporaryDirectory() as d:
            p=self.state(Path(d));before=p.read_bytes()
            r=resolve_slot(p,'2026-12-02T06:59:59Z','early',claim=True)
            self.assertEqual(r['status'],'not_due');self.assertEqual(p.read_bytes(),before)

    def test_delayed_execution_keeps_recorded_nominal_hour(self):
        from liveclip.schedule_anchor import resolve_slot
        with tempfile.TemporaryDirectory() as d:
            p=self.state(Path(d));r=resolve_slot(p,'2026-12-02T07:29:00Z','run15',claim=True)
            self.assertEqual(r['planned_slot_bjt'],'2026-12-02T15:00:00+08:00')
            self.assertEqual(r['target_start'],'2026-12-02T12:00:00+08:00')
            self.assertEqual(json.loads(p.read_text())['next_slot_bjt'],'2026-12-02T16:00:00+08:00')

    def test_one_run_cannot_consume_two_slots(self):
        from liveclip.schedule_anchor import resolve_slot
        with tempfile.TemporaryDirectory() as d:
            p=self.state(Path(d));a=resolve_slot(p,'2026-12-02T09:00:00Z','delayed',claim=True)
            b=resolve_slot(p,'2026-12-02T09:00:00Z','delayed',claim=True)
            self.assertEqual(a['planned_slot_bjt'],b['planned_slot_bjt'])
            self.assertEqual(len(json.loads(p.read_text())['claims']),1)

    def test_peek_does_not_claim_and_missing_checkpoint_does_not_guess(self):
        from liveclip.schedule_anchor import resolve_slot
        with tempfile.TemporaryDirectory() as d:
            p=self.state(Path(d));before=p.read_bytes()
            self.assertEqual(resolve_slot(p,'2026-12-02T07:00:00Z','r')['status'],'due')
            self.assertEqual(p.read_bytes(),before)
            p.unlink()
            with self.assertRaises(FileNotFoundError):resolve_slot(p,'2026-12-02T07:00:00Z','r')

    def test_tampered_next_slot_cannot_skip_pending_work(self):
        from liveclip.schedule_anchor import resolve_slot
        with tempfile.TemporaryDirectory() as d:
            p=self.state(Path(d));s=json.loads(p.read_text());s['next_slot_bjt']='2026-12-02T16:00:00+08:00';p.write_text(json.dumps(s))
            with self.assertRaises(ValueError):resolve_slot(p,'2026-12-02T08:00:00Z','r',claim=True)

    def test_download_claim_requires_acquisition_role_and_same_owner(self):
        from liveclip.schedule_anchor import validate_acquisition_command
        validate_acquisition_command('python -m liveclip.workflow_locks --owner run --resource acquisition','run')
        validate_acquisition_command('python -m liveclip.workflow_locks --resource desktop --resource=acquisition --owner=run','run')
        for command in ['python -m liveclip.workflow_locks --owner run --resource clipping',
                        'python -m liveclip.workflow_locks --owner wrong --resource acquisition',
                        'python -m liveclip.workflow_locks --owner run --resource acquisition --resource clipping',
                        'python -m other --owner run --resource acquisition',
                        'python -m liveclip.workflow_locks --owner run --resource']:
            with self.subTest(command=command),self.assertRaises(ValueError):validate_acquisition_command(command,'run')

    def test_claim_holder_must_lock_this_project_not_another_root(self):
        import subprocess,sys
        from liveclip.schedule_anchor import validate_acquisition_holder
        from liveclip.workflow_locks import hold_resources
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory).resolve();other=root/'other';other.mkdir()
            child=subprocess.Popen([sys.executable,'-m','liveclip.workflow_locks','--root',str(other),'--owner','run','--resource','acquisition'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
            try:
                self.assertEqual(json.loads(child.stdout.readline())['status'],'acquired')
                validate_acquisition_holder(other,child.pid,'run')
                with hold_resources(root,['acquisition'],'different-holder'):
                    with self.assertRaises(ValueError):validate_acquisition_holder(root,child.pid,'run')
            finally:
                child.communicate('\n',timeout=5)
            with self.assertRaises((ValueError,subprocess.SubprocessError)):
                validate_acquisition_holder(other,child.pid,'run')
