import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class ProjectCLITests(unittest.TestCase):
    def cli(self):
        from liveclip import project_cli
        return project_cli

    def test_four_module_commands_are_explicit_and_forward_arguments(self):
        cli = self.cli()
        cases = {
            "acquire": ["-m", "liveclip.download_registry"],
            "clip": ["-m", "liveclip.temporal_pilot.cli"],
            "deliver": ["-m", "liveclip.batch_delivery"],
            "material": ["scripts/material_worker.py"],
        }
        for name, target in cases.items():
            with self.subTest(name=name), patch.object(cli.subprocess, "call", return_value=7) as call:
                self.assertEqual(cli.main([name, "--", "--help"]), 7)
                command = call.call_args.args[0]
                self.assertEqual(command[0], cli.sys.executable)
                self.assertEqual(command[1:], target + ["--help"])
                self.assertEqual(call.call_args.kwargs["cwd"], cli.PROJECT_ROOT)

    def test_empty_checkout_status_does_not_create_files_or_start_work(self):
        cli = self.cli()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(cli.subprocess, "call") as call, contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["status", "--root", tmp]), 0)
            report = json.loads(out.getvalue())
            self.assertEqual(report["material"]["status"], "unconfigured")
            self.assertEqual(report["clipping"]["status"], "unconfigured")
            self.assertFalse(list(root.iterdir()))
            call.assert_not_called()

    def test_corrupt_status_reports_unknown_not_zero(self):
        cli = self.cli()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root / "data/material_worker/queue.sqlite3"
            p.parent.mkdir(parents=True)
            p.write_bytes(b"corrupt database")
            config = root / "config/temporal_pilot_discovery.json"
            config.parent.mkdir()
            config.write_text("{bad")
            report = cli.local_status(root)
            self.assertEqual(report["material"]["status"], "unknown")
            self.assertNotIn("counts", report["material"])

    def test_existing_queue_is_read_only_and_has_real_counts(self):
        cli = self.cli()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "data/material_worker/queue.sqlite3"
            path.parent.mkdir(parents=True)
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE jobs(key TEXT, state TEXT)")
                db.execute("INSERT INTO jobs VALUES (?,?)", ("test", json.dumps({"status": "complete"})))
            previous = path.read_bytes()
            self.assertEqual(cli.local_status(root)["material"]["counts"], {"complete": 1})
            self.assertEqual(path.read_bytes(), previous)

    def test_acquisition_status_reads_actual_download_registry_without_mutation(self):
        cli = self.cli()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "data/downloaded_windows.sqlite3"
            path.parent.mkdir()
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE windows(status TEXT)")
                db.executemany("INSERT INTO windows VALUES (?)", [("complete",), ("pending",)])
            before = path.read_bytes()
            self.assertEqual(cli.local_status(root)["acquisition"]["counts"], {"complete": 1, "pending": 1})
            self.assertEqual(path.read_bytes(), before)

    def test_cycle_feedback_blocker_and_corrupt_registry_remain_visible(self):
        cli = self.cli()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "data/downloaded_windows.sqlite3"
            path.parent.mkdir()
            path.write_bytes(b"broken")
            cycle = root / "data/video_acquisition/cycle_status.json"
            cycle.parent.mkdir()
            cycle.write_text(json.dumps({"enabled": True, "can_acquire": False, "reason": "waiting_feedback"}))
            report = cli.local_status(root)
            self.assertEqual(report["acquisition"]["status"], "unknown")
            self.assertFalse(report["acquisition_cycle"]["value"]["can_acquire"])

    def test_no_command_only_shows_help_and_rejects_unknown_command(self):
        cli = self.cli()
        with patch.object(cli.subprocess, "call") as call, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main([]), 0)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                cli.main(["start-everything"])
            self.assertEqual(error.exception.code, 2)
            call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
