import tempfile, unittest
from pathlib import Path
from liveclip.daily_budget import DailyBudget

class DailyBudgetTests(unittest.TestCase):
 def test_tracks_more_than_eleven_and_reuses_without_charging(self):
  with tempfile.TemporaryDirectory() as d:
   q=DailyBudget(Path(d)/'budget.db')
   for i in range(24):self.assertEqual(q.reserve('2026-11-19',f'window{i}'),'reserved')
   self.assertEqual(q.reserve('2026-11-19','window0'),'existing')
   self.assertEqual(q.reserve('2026-11-19','window24'),'reserved')
   self.assertEqual(q.reserve('2026-11-20','window11'),'reserved')
