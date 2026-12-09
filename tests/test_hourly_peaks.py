import unittest
from datetime import datetime,timedelta,timezone
from liveclip.hourly_peaks import select_hour

class HourlyPeakTests(unittest.TestCase):
 def samples(self):
  start=datetime(2026,11,20,14,tzinfo=timezone(timedelta(hours=8)))
  return [{'time':(start+timedelta(minutes=i)).isoformat(),'sales':0} for i in range(60)]
 def test_all_minutes_at_least_800_are_selected_in_time_order(self):
  rows=self.samples();rows[2]['sales']=870.2;rows[12]['sales']=827
  self.assertEqual([r['sales'] for r in select_hour(rows,rows[0]['time'])],[870.2,827])
 def test_threshold_returns_all_high_points(self):
  rows=self.samples();rows[2]['sales']=1000;rows[12]['sales']=1200
  self.assertEqual(len(select_hour(rows,rows[0]['time'])),2)
 def test_no_peak_below_600(self):
  rows=self.samples();rows[4]['sales']=599
  self.assertEqual(select_hour(rows,rows[0]['time']),[])
 def test_incomplete_hour_blocks_selection(self):
  rows=self.samples();rows[2]['sales']=900
  with self.assertRaises(ValueError):select_hour(rows[:-1],rows[0]['time'])
 def test_800_is_inclusive_and_adjacent_high_points_are_not_discarded(self):
  rows=self.samples();rows[2]['sales']=799.99;rows[3]['sales']=800;rows[4]['sales']=800;rows[5]['sales']=800.01
  self.assertEqual([r['sales'] for r in select_hour(rows,rows[0]['time'])],[800,800,800.01])
