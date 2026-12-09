import asyncio
import os
from pathlib import Path
import signal
import sys
import tempfile
import unittest


class ProcessTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_kills_process_group(self):
        from liveclip.temporal_pilot.activities import run_process
        with tempfile.TemporaryDirectory() as d:
            marker=Path(d)/'pid'
            script="import os,time,pathlib; pathlib.Path(%r).write_text(str(os.getpid())); time.sleep(60)" % str(marker)
            task=asyncio.create_task(run_process([sys.executable,'-c',script],b'',Path(d)/'log',lambda:None,timeout=10))
            for _ in range(100):
                if marker.exists():break
                await asyncio.sleep(.02)
            self.assertTrue(marker.exists())
            pid=int(marker.read_text()); task.cancel()
            with self.assertRaises(asyncio.CancelledError):await task
            with self.assertRaises(ProcessLookupError):os.kill(pid,0)

    async def test_timeout_kills_child(self):
        from liveclip.temporal_pilot.activities import run_process
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(TimeoutError):
                await run_process([sys.executable,'-c','import time;time.sleep(60)'],b'',Path(d)/'log',lambda:None,timeout=.1)

if __name__=='__main__':unittest.main()
