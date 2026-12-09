from datetime import datetime, timezone
import json
import tempfile
import unittest
from pathlib import Path

from liveclip import reviewed_delivery


class RecoveryTests(unittest.TestCase):
    def test_uncertain_batch_does_not_hide_ready_batch_or_resend_sent_half(self):
        from liveclip.delivery_recovery import plan
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            base=root/'outputs/reviewed_delivery/batches'
            for name,archives in [('a',{'originals':{'status':'uncertain'},'highlights':{'status':'ready'}}),('b',{'originals':{'status':'sent'},'highlights':{'status':'ready'}})]:
                p=base/name;p.mkdir(parents=True)
                (p/'delivery_state.json').write_text(json.dumps({'archives':archives}))
            result=plan(root)
            self.assertEqual([(Path(x['state_path']).parent.name,x['archive']) for x in result['send']], [('b','highlights')])
            self.assertEqual(len(result['reconcile']),1)

    def test_hold_prevents_all_actions(self):
        from liveclip.delivery_recovery import plan
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'outputs').mkdir()
            (root/'outputs/control_state.json').write_text('{"workflow_hold":true}')
            self.assertEqual(plan(root)['status'],'held')

    def test_retry_requires_all_negative_evidence_and_is_bounded(self):
        from liveclip.delivery_recovery import recovery_action
        a={'status':'uncertain','path':'/x/a.zip','sha256':'abc','send_attempt_count':1}
        e={'checked_at':datetime.now(timezone.utc).isoformat(),'recipient':'邵鹏辉','filename':'a.zip','sha256':'abc','exact_chat_search_complete':True,'file_absent':True,'no_upload_in_progress':True,'confirmation_cancelled':True,'normal_chat_restored':True,'evidence_path':__file__}
        self.assertEqual(recovery_action(a,e),'retry_once')
        for field in ('exact_chat_search_complete','file_absent','no_upload_in_progress','confirmation_cancelled','normal_chat_restored'):
            self.assertEqual(recovery_action(a,{**e,field:False}),'isolate')
        self.assertEqual(recovery_action({**a,'send_attempt_count':2},e),'isolate')
        self.assertEqual(recovery_action(a,{**e,'recipient':'other'}),'isolate')
        self.assertEqual(recovery_action({'status':'sent'},e),'skip_sent')
        self.assertEqual(recovery_action(a,{**e,'checked_at':'2020-01-01T00:00:00+00:00'}),'isolate')
        self.assertEqual(recovery_action(a,{**e,'evidence_path':'/missing/evidence'}),'isolate')

    def test_upload_in_progress_is_never_retried(self):
        from liveclip.delivery_recovery import recovery_action
        self.assertEqual(recovery_action({'status':'sending'},{'upload_in_progress':True}),'wait_upload')

    def test_prepare_publishes_recovery_plan(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            result=reviewed_delivery.prepare(root)
            self.assertIn('delivery_actions',result)
            self.assertEqual(result['delivery_actions']['send'],[])

    def test_resume_order_half_pair_first_then_source_time_and_summary(self):
        from liveclip.delivery_recovery import plan
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for name,peak,orig in [('a','2026-11-26T03:45:00+00:00','ready'),('z','2026-11-26T00:14:00+00:00','ready'),('m','2026-11-26T05:37:00+00:00','sent')]:
                p=root/'outputs/reviewed_delivery/batches'/name;p.mkdir(parents=True)
                (p/'delivery_state.json').write_text(json.dumps({'clips':[{'sha256':name}], 'original_keys':[{'stream':'s','peak':peak}], 'archives':{'originals':{'status':orig},'highlights':{'status':'ready'}}}))
            r=plan(root)
            self.assertEqual([(Path(x['state_path']).parent.name,x['archive']) for x in r['send']], [('m','highlights'),('z','originals'),('z','highlights'),('a','originals'),('a','highlights')])
            self.assertEqual(r['summary']['pending_batches'],3)
            self.assertEqual(r['summary']['pending_archives'],5)
            self.assertEqual(r['summary']['pending_clips'],3)
            self.assertEqual(r['send'][1]['source_peaks_bjt'],['2026-11-26T08:14:00+08:00'])
            self.assertEqual(len(r['round']),3)
            self.assertEqual(r['next_cursor']['archive'],'highlights')
            # After receipt persistence, recompute rather than replay old cursor.
            p=root/'outputs/reviewed_delivery/batches/m/delivery_state.json'
            s=json.loads(p.read_text());s['archives']['highlights']['status']='sent';p.write_text(json.dumps(s))
            self.assertEqual(Path(plan(root)['next_cursor']['state_path']).parent.name,'z')
