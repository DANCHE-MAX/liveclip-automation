import unittest,tempfile,json
from pathlib import Path
from openpyxl import load_workbook
from PIL import Image
from liveclip.weekly_material.artifacts import build
from liveclip.weekly_material.worker import top10
from liveclip.weekly_material.core import ROOT
class ArtifactTests(unittest.TestCase):
 @unittest.skipUnless((ROOT/'outputs/weekly_material_20261123_20261129/result.json').exists(), 'Private historical snapshot is intentionally not published')
 def test_real_snapshot_exports_preserve_values_and_missing(self):
  data=json.loads((ROOT/'outputs/weekly_material_20261123_20261129/result.json').read_text());rows=data['all_materials']
  with tempfile.TemporaryDirectory() as temp:
   files=build(Path(temp),rows,top10(rows),'2026-11-23','2026-11-29')
   wb=load_workbook(files[2],data_only=True)
   self.assertEqual(wb.sheetnames,['上周前十','综合前十','全部素材','查询说明','综合候选明细'])
   self.assertEqual(wb['全部素材'].max_row,345);self.assertEqual(wb['综合前十'].max_row,11)
   self.assertEqual(wb['上周前十']['K2'].value,4292);self.assertEqual(wb['上周前十']['G2'].value,.0514)
   self.assertEqual(sum(wb['全部素材'].cell(i,11).value is None for i in range(2,346)),64)
   self.assertNotIn('尚未建立',str(list(wb['查询说明'].values)))
   for path in files[:2]:
    with Image.open(path) as im:
     self.assertEqual(im.width,3000);self.assertGreater(im.height,1500);im.verify()
