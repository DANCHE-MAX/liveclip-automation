import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import tests.test_reviewed_delivery as queue_tests


def fixture(root):
    report,sha=queue_tests.ReviewedQueueTests().fixture(root)
    data=json.loads(report.read_text());old=Path(data['source'])
    source=old.with_name('CANOTWAIT 2026-12-02 12_11-12_17.mp4');old.rename(source)
    data['source']=str(source);data['generated_at']='2026-12-02T15:20:00+08:00'
    data['source_registration'][0]['peak']='2026-12-02T12:14:00+08:00'
    data['accepted'][0]['final_verification']={'status':'verified'}
    report.write_text(json.dumps(data))
    with sqlite3.connect(root/'data/downloaded_windows.sqlite3') as db:
        db.execute('update windows set path=?,peak=?',(str(source),data['source_registration'][0]['peak']))
    from liveclip.clip_folder import archive_review
    folder=Path(archive_review(report,root/'data/剪辑归档')['path'])
    return report,sha,folder


class SingleDeliveryTests(unittest.TestCase):
    def test_one_archive_real_members_recovery_and_cross_format_dedup(self):
        from liveclip.reviewed_delivery import prepare
        from liveclip.delivery_recovery import plan
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);report,sha,folder=fixture(root)
            with patch('liveclip.paired_delivery.media_probe',return_value={'audio':True,'video':True,'duration':20}),patch('liveclip.single_delivery.media_probe',return_value={'audio':True,'video':True,'duration':362}):
                first=prepare(root);second=prepare(root)
            self.assertEqual(first['new_clip_count'],1)
            state=json.loads(Path(first['new_state_path']).read_text())
            self.assertEqual(set(state['archives']),{'batch'})
            self.assertEqual(second['new_clip_count'],0)
            archive=state['archives']['batch']
            self.assertEqual(Path(archive['path']).name,folder.name+'.zip')
            with zipfile.ZipFile(archive['path']) as z:
                self.assertEqual(set(z.namelist()),{folder.name+'/'+p.name for p in folder.iterdir()})
                self.assertEqual(z.read(folder.name+'/clip_01.mp4'),b'fixture')
            self.assertEqual(plan(root)['send'][0]['archive'],'batch')
            state['archives']['batch']['status']='sending'
            Path(first['new_state_path']).write_text(json.dumps(state))
            self.assertFalse(plan(root)['send'])
            self.assertEqual(len(plan(root)['reconcile']),1)
            with patch('liveclip.paired_delivery.media_probe',return_value={'audio':True,'video':True,'duration':20}):
                self.assertEqual(prepare(root)['new_clip_count'],0)

    def test_changed_copy_blocks_zip_creation(self):
        from liveclip.reviewed_delivery import prepare
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);_,_,folder=fixture(root)
            (folder/'clip_01.mp4').write_bytes(b'changed')
            with patch('liveclip.paired_delivery.media_probe',return_value={'audio':True,'video':True,'duration':20}):
                result=prepare(root)
            self.assertEqual(result['new_clip_count'],0)
            self.assertTrue(result['issues'])
            self.assertFalse(list((root/'outputs/reviewed_delivery').rglob('*.zip')))

    def test_send_intent_requires_identity_and_receipt_requires_file_list(self):
        from liveclip.reviewed_delivery import prepare
        from liveclip import single_delivery
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);fixture(root)
            with patch('liveclip.paired_delivery.media_probe',return_value={'audio':True,'video':True,'duration':20}),patch('liveclip.single_delivery.media_probe',return_value={'audio':True,'video':True,'duration':362}):
                result=prepare(root)
            sp=Path(result['new_state_path']);state=json.loads(sp.read_text());a=state['archives']['batch']
            from datetime import datetime,timezone
            proof=root/'proof.txt';proof.write_text('UI evidence fixture')
            evidence={'recipient':'邵鹏辉','personal_chat':True,'filename':Path(a['path']).name,'sha256':a['sha256'],'evidence_path':str(proof),'checked_at':datetime.now(timezone.utc).isoformat(),'confirmation_verified':True}
            single_delivery.record_event(root,sp,'intent',evidence)
            with self.assertRaises(ValueError):single_delivery.record_event(root,sp,'intent',evidence)
            with self.assertRaises(ValueError):single_delivery.record_event(root,sp,'sent',evidence)
            evidence.update(file_list_verified=True,size_bytes=a['size_bytes'],sender='段超',send_time='2026-12-02T15:41:00+08:00',recipient_verified=True,filename_verified=True,upload_complete=True,no_failure_marker=True)
            single_delivery.record_event(root,sp,'sent',evidence)
            self.assertEqual(json.loads(sp.read_text())['archives']['batch']['status'],'sent')
