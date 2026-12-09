import asyncio,unittest
from unittest.mock import patch
from datetime import datetime,timezone
from temporalio.exceptions import ActivityError,CancelledError
from liveclip.temporal_pilot.workflow import ClipPilotV1
class CancellationTests(unittest.IsolatedAsyncioTestCase):
 async def test_activity_cancellation_does_not_become_retry(self):
  error=ActivityError('cancelled',scheduled_event_id=1,started_event_id=2,identity='w',activity_type='clip_pilot_step_v1',activity_id='1',retry_state=None)
  error.__cause__=CancelledError('cancelled')
  w=ClipPilotV1()
  with patch('liveclip.temporal_pilot.workflow.workflow.patched',return_value=True),patch('liveclip.temporal_pilot.workflow.workflow.now',return_value=datetime.now(timezone.utc)),patch('liveclip.temporal_pilot.workflow.workflow.execute_activity',side_effect=error),patch('liveclip.temporal_pilot.workflow.workflow.wait_condition',side_effect=AssertionError('Must not retry')):
   with self.assertRaises(asyncio.CancelledError):await w.run({'job':{'id':'test'}})
  self.assertEqual(w.state['status'],'cancelled')
