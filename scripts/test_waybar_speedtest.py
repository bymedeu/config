#!/usr/bin/env python3
"""Exercise Waybar speed test display and recovery without network traffic."""

import fcntl
import json
import runpy
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).with_name("waybar-speedtest.py")
SPEEDTEST = runpy.run_path(str(SCRIPT))
REPORT = [
    {
        "download": 2352.85,
        "upload": 615.25,
        "ping": 12.5,
        "client": {"ip": "192.0.2.1"},
        "server": {"name": "Example server"},
    }
]


class SpeedtestTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.cache = Path(temporary.name) / "speedtest"

    def test_backend_report_keeps_mbps_and_discards_metadata(self):
        with patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(REPORT)),
        ):
            SPEEDTEST["run_test"](self.cache, "unused")
        state = json.loads((self.cache / "result.json").read_text())
        self.assertEqual(
            set(state["result"]), {"download", "upload", "ping", "measured"}
        )
        result = SPEEDTEST["status"](self.cache, "unused")
        self.assertEqual(result["text"], "2352.8 Mb/s")
        self.assertIn("Upload: 615.2 Mb/s", result["tooltip"])
        self.assertIn("Ping: 12.5 ms", result["tooltip"])
        self.assertIn("Measured: ", result["tooltip"])

    def test_failed_or_invalid_reply_retains_last_result(self):
        run_test = SPEEDTEST["run_test"]
        with patch(
            "subprocess.run",
            return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(REPORT)),
        ):
            run_test(self.cache, "unused")
        saved = SPEEDTEST["read_state"](self.cache / "result.json")["result"]
        for output in ("null", "[]", '[{"download": true, "upload": 1, "ping": 1}]'):
            with (
                self.subTest(output=output),
                patch(
                    "subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, stdout=output),
                ),
            ):
                run_test(self.cache, "unused")
            result = SPEEDTEST["status"](self.cache, "unused")
            self.assertEqual(result["class"], "stale")
            self.assertIn("Speed test failed", result["tooltip"])
            self.assertEqual(
                SPEEDTEST["read_state"](self.cache / "result.json")["result"], saved
            )

    def test_stale_running_marker_recovers_after_lock_holder_exits(self):
        self.cache.mkdir()
        (self.cache / "result.json").write_text(
            json.dumps(
                {
                    "status": "running",
                    "result": {
                        "download": 87,
                        "upload": 83,
                        "ping": 7,
                        "measured": time.time(),
                    },
                }
            )
        )
        with (self.cache / "test.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(
                SPEEDTEST["status"](self.cache, "unused")["text"], "Testing…"
            )
            with patch("subprocess.run") as backend:
                SPEEDTEST["run_test"](self.cache, "unused")
            backend.assert_not_called()
        result = SPEEDTEST["status"](self.cache, "unused")
        self.assertEqual(result["text"], "87.0 Mb/s")
        self.assertEqual(result["class"], "stale")
        self.assertIn("interrupted", result["tooltip"])

    def test_offline_status_does_not_invoke_installed_backend(self):
        with patch("subprocess.run") as backend:
            result = SPEEDTEST["status"](self.cache, "fake-installed-backend")
        backend.assert_not_called()
        self.assertEqual(result["text"], "Test")
        self.assertFalse(self.cache.exists())

    def test_command_timeout_marks_previous_measurement_stale(self):
        with patch(
            "subprocess.run", side_effect=subprocess.TimeoutExpired("unused", 120)
        ):
            SPEEDTEST["run_test"](self.cache, "unused")
        result = SPEEDTEST["status"](self.cache, "unused")
        self.assertEqual(result["text"], "Test")
        self.assertIn("Speed test failed", result["tooltip"])


if __name__ == "__main__":
    unittest.main()
