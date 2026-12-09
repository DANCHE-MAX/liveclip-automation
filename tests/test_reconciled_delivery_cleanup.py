import tempfile,unittest
from pathlib import Path
from liveclip.reconciled_delivery_cleanup import validate_items
from liveclip.media_lifecycle import sha256
class Tests(unittest.TestCase):
 def test_protected_queue_copy_rejected(self):
  with tempfile.TemporaryDirectory() as t:
   r=Path(t).resolve();p=r/'data/material_worker/spool/x.mp4';p.parent.mkdir(parents=True);p.write_bytes(b'x')
   with self.assertRaises(ValueError):validate_items(r,[{'path':str(p),'sha256':sha256(p)}])
 def test_changed_file_rejected(self):
  with tempfile.TemporaryDirectory() as t:
   r=Path(t).resolve();p=r/'x.mp4';p.write_bytes(b'x')
   with self.assertRaises(ValueError):validate_items(r,[{'path':str(p),'sha256':'bad'}])
 def test_missing_original_is_audited_but_missing_clip_still_blocks(self):
  from liveclip.reconciled_delivery_cleanup import separate_missing_originals
  with tempfile.TemporaryDirectory() as t:
   r=Path(t).resolve();original={'path':str(r/'missing.mp4'),'sha256':'a'*64,'kind':'原片'}
   kept,missing=separate_missing_originals(r,[original]);self.assertEqual(kept,[]);self.assertEqual(missing,[original])
   clip={**original,'kind':'切片'};kept,missing=separate_missing_originals(r,[clip]);self.assertEqual(kept,[clip]);self.assertEqual(missing,[])
