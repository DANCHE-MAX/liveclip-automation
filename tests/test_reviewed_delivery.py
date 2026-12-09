import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch


class ReviewedQueueTests(unittest.TestCase):
    def fixture(self,root):
        (root/'data/library_upload').mkdir(parents=True)
        (root/'data/post_upload').mkdir()
        work=root/'outputs/hourly_runs/hour';work.mkdir(parents=True)
        from tests.test_paired_delivery import ArchivePostUploadIntegrationTests
        report,reg,queue,ledger,sha=ArchivePostUploadIntegrationTests().make_fixture(work)
        reg.rename(root/'data/downloaded_windows.sqlite3')
        queue.rename(root/'data/library_upload/queue.sqlite3')
        ledger.rename(root/'data/post_upload/state.json')
        (work/'run_state.json').write_text(json.dumps({'review_reports':[str(report)]}))
        # An accepted draft exists but is absent from final run-state references.
        draft=work/'draft';draft.mkdir();(draft/'review_report.json').write_text(json.dumps({'status':'complete','accepted':[{'sha256':'draft'}]}))
        return report,sha

    def test_prepare_is_idempotent_ignores_draft_and_skips_broken_report(self):
        from liveclip.reviewed_delivery import prepare
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            from tests.test_single_delivery import fixture
            report,sha,_=fixture(root)
            s=report.parent/'run_state.json';s.write_text(json.dumps({'review_reports':[str(report),str(report.parent/'missing.json')]}))
            with patch('liveclip.paired_delivery.media_probe',return_value={'audio':True,'video':True,'duration':20}), patch('liveclip.single_delivery.media_probe',return_value={'audio':True,'video':True,'duration':362}):
                first=prepare(root);second=prepare(root)
            self.assertEqual(first['new_clip_count'],1)
            self.assertEqual(second['new_clip_count'],0)
            states=list((root/'outputs/reviewed_delivery/batches').glob('*/delivery_state.json'))
            self.assertEqual(len(states),1)
            state=json.loads(states[0].read_text())
            self.assertEqual([c['sha256'] for c in state['clips']],[sha])
            self.assertEqual(state['delivery_policy'],'reviewed_first_v1')
            self.assertTrue(first['issues'])

    def test_malformed_json_shapes_do_not_block_valid_review(self):
        from liveclip.reviewed_delivery import prepare
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            from tests.test_single_delivery import fixture
            report,sha,_=fixture(root)
            broken=report.parent/'broken.json';broken.write_text('[]')
            state=report.parent/'run_state.json'
            state.write_text(json.dumps({'review_reports':[str(broken),str(report)]}))
            other=root/'outputs/hourly_runs/broken/run_state.json';other.parent.mkdir();other.write_text('[]')
            with patch('liveclip.paired_delivery.media_probe',return_value={'audio':True,'video':True,'duration':20}), patch('liveclip.single_delivery.media_probe',return_value={'audio':True,'video':True,'duration':362}):
                result=prepare(root)
            self.assertEqual(result['new_clip_count'],1)
            self.assertEqual(len(result['issues']),2)
            self.assertTrue((root/'outputs/reviewed_delivery/index.json').is_file())

    def test_uncertain_legacy_send_owns_hash_even_without_paired_format(self):
        from liveclip.reviewed_delivery import prepare
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);report,sha=self.fixture(root)
            p=root/'outputs/legacy/delivery_state.json';p.parent.mkdir();p.write_text(json.dumps({'status':'uncertain','source_files':[{'sha256':sha}]}))
            result=prepare(root)
            self.assertEqual(result['new_clip_count'],0)
            self.assertFalse(list((root/'outputs/reviewed_delivery').rglob('highlights.zip')))

    def test_manual_exclusion_and_hold_are_respected(self):
        from liveclip.reviewed_delivery import prepare
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);report,sha=self.fixture(root)
            p=root/'outputs/control_state.json'
            p.write_text(json.dumps({'workflow_hold':True}))
            self.assertEqual(prepare(root)['status'],'held')
            exclusion=root/'outputs/exclusions.json';exclusion.write_text(json.dumps({'exclusions':[{'sha256':sha}]}))
            p.write_text(json.dumps({'post_upload_exclusions':str(exclusion)}))
            self.assertEqual(prepare(root)['new_clip_count'],0)
