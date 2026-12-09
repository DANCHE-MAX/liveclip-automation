from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch, Mock
from liveclip.weekly_material import schedule

class ScheduleTests(TestCase):
 def test_boundaries(self):
  for stamp,allowed in [('2026-12-06T18:59:59+08:00',False),('2026-12-06T19:00:00+08:00',True),('2026-12-07T00:00:00+08:00',True),('2026-12-07T11:59:59+08:00',True),('2026-12-07T12:00:00+08:00',False),('2026-12-04T13:00:00+08:00',False)]:
   self.assertEqual(schedule.is_open(datetime.fromisoformat(stamp)),allowed,stamp)
  self.assertTrue(schedule.is_open(datetime(2026,12,6,11,tzinfo=timezone.utc)))
 def test_next_open(self):
  self.assertEqual(schedule.next_open(datetime.fromisoformat('2026-12-07T12:00:00+08:00')).isoformat(),'2026-12-13T19:00:00+08:00')
 def test_direct_api_blocked_before_credentials(self):
  from liveclip.weekly_material.api import OfficialAPI
  with patch.object(schedule,'now',return_value=datetime.fromisoformat('2026-12-04T13:00:00+08:00')),patch('liveclip.qianchuan_auth.load_service') as load:
   with self.assertRaises(schedule.OutsideWindow):OfficialAPI(lambda:None,Mock())
   load.assert_not_called()
 def test_check_blocks_after_boundary(self):
  check=Mock()
  with patch.object(schedule,'now',return_value=datetime.fromisoformat('2026-12-07T12:00:00+08:00')):
   with self.assertRaises(schedule.OutsideWindow):schedule.guard(check)()
  check.assert_not_called()
