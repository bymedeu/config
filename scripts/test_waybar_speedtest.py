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
from types import SimpleNamespace
from unittest.mock import Mock, patch

from waybar_speedtest_hover import LABEL_MARKER, NAME, SHOWING, DrawerListener
from waybar_speedtest_server import (
    MAX_AGE,
    cached_server,
    match_server,
    network_fingerprint,
)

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

    def test_hover_backoff_covers_failure_click_bypasses_and_elapsed_hover_runs(self):
        run_test = SPEEDTEST["run_test"]
        reply = subprocess.CompletedProcess([], 0, stdout=json.dumps(REPORT))
        clock = 1_000_000_000
        with (
            patch("time.time", return_value=clock) as now,
            patch("subprocess.run", side_effect=[OSError(), reply, reply]) as backend,
        ):
            run_test(self.cache, "unused", hover=True)
            now.return_value = clock + 1
            run_test(self.cache, "unused", hover=True)
            self.assertEqual(backend.call_count, 1)
            run_test(self.cache, "unused")
            self.assertEqual(backend.call_count, 2)
            now.return_value = clock + 60
            run_test(self.cache, "unused", hover=True)
            self.assertEqual(backend.call_count, 2)
            now.return_value = clock + 61
            run_test(self.cache, "unused", hover=True)
            self.assertEqual(backend.call_count, 3)

    def test_invalid_attempt_does_not_discard_valid_result_or_block_retry(self):
        self.cache.mkdir()
        (self.cache / "result.json").write_text(
            json.dumps(
                {
                    "status": "ready",
                    "attempted": float("inf"),
                    "result": {
                        "download": 87,
                        "upload": 83,
                        "ping": 7,
                        "measured": time.time(),
                    },
                }
            )
        )
        with patch("subprocess.run", side_effect=OSError()) as backend:
            SPEEDTEST["run_test"](self.cache, "unused", hover=True)
        backend.assert_called_once()
        self.assertEqual(SPEEDTEST["status"](self.cache, "unused")["text"], "87.0 Mb/s")

    def test_remembered_server_is_used_and_dropped_on_failure(self):
        run_test = SPEEDTEST["run_test"]
        reply = subprocess.CompletedProcess(
            [],
            0,
            stdout=json.dumps(
                [{**REPORT[0], "server": {"url": "https://example.net/speed/"}}]
            ),
        )
        listing = subprocess.CompletedProcess(
            [], 0, stdout=json.dumps([{"id": 42, "server": "//example.net/speed"}])
        )
        globals_ = run_test.__globals__
        with (
            patch.dict(globals_, {"network_fingerprint": lambda: "same-network"}),
            patch(
                "subprocess.run",
                side_effect=[reply, listing, OSError(), reply, listing],
            ) as command,
        ):
            run_test(self.cache, "unused")
            first = command.call_args_list[0].args[0]
            self.assertNotIn("--server", first)
            self.assertEqual(first[first.index("--duration") + 1], "4")
            self.assertTrue((self.cache / "server.json").exists())
            run_test(self.cache, "unused")
            self.assertEqual(command.call_args.args[0][-2:], ["--server", "42"])
            self.assertEqual(command.call_count, 3)
            self.assertFalse((self.cache / "server.json").exists())
            self.assertEqual(
                SPEEDTEST["status"](self.cache, "unused")["class"], "stale"
            )
            run_test(self.cache, "unused")
            self.assertNotIn("--server", command.call_args_list[3].args[0])

    def test_discovery_timeout_leaves_result_available(self):
        run_test = SPEEDTEST["run_test"]
        reply = subprocess.CompletedProcess(
            [],
            0,
            stdout=json.dumps(
                [{**REPORT[0], "server": {"url": "https://example.net/speed/"}}]
            ),
        )
        with (
            patch.dict(
                run_test.__globals__, {"network_fingerprint": lambda: "network"}
            ),
            patch(
                "subprocess.run",
                side_effect=[reply, subprocess.TimeoutExpired("curl", 3)],
            ),
        ):
            run_test(self.cache, "unused")
        self.assertEqual(SPEEDTEST["status"](self.cache, "unused")["class"], "ready")
        self.assertFalse((self.cache / "server.json").exists())


class ServerDiscoveryTests(unittest.TestCase):
    def test_match_normalizes_scheme_and_trailing_slash_but_not_path_or_port(self):
        servers = [
            {"id": 11, "server": "//fixture.test/speed/"},
            {"id": 12, "server": "https://fixture.test/speed-other"},
            {"id": 13, "server": "https://fixture.test:8443/speed"},
            {"id": 14, "server": "https://fixture.test/speed?instance=1"},
        ]
        self.assertEqual(match_server("https://FIXTURE.test:443/speed", servers), 11)
        self.assertEqual(match_server("https://fixture.test:8443/speed/", servers), 13)
        self.assertIsNone(
            match_server("https://fixture.test/speed?instance=2", servers)
        )
        self.assertIsNone(
            match_server("https://other.test@fixture.test/speed", servers)
        )
        self.assertIsNone(
            match_server(
                "https://fixture.test/speed",
                [
                    *servers,
                    {
                        "id": 15,
                        "server": "//fixture.test/speed",
                    },
                ],
            )
        )

    def test_default_gateway_change_invalidates_cached_server_and_expiry_applies(self):
        with tempfile.TemporaryDirectory() as temporary:
            route = Path(temporary) / "route"
            cached = Path(temporary) / "server.json"
            first_route = "Iface Destination Gateway Flags RefCnt Use Metric Mask\n" + (
                "wlan0 00000000 0101A8C0 0003 0 0 600 00000000\n"
            )
            route.write_text(first_route)
            network = network_fingerprint(route)
            self.assertIsNotNone(network)
            now = time.time()
            cached.write_text(
                json.dumps({"id": 77, "network": network, "measured": now})
            )
            self.assertEqual(cached_server(cached, network), 77)
            route.write_text(first_route.replace("0101A8C0", "0102A8C0"))
            other = network_fingerprint(route)
            self.assertIsNotNone(other)
            self.assertNotEqual(other, network)
            self.assertIsNone(cached_server(cached, other))
            with patch("time.time", return_value=now + MAX_AGE):
                self.assertIsNone(cached_server(cached, network))


class HoverEventTests(unittest.TestCase):
    def setUp(self):
        self.trigger = Mock()
        atspi = SimpleNamespace(
            Role=SimpleNamespace(LABEL="label"),
            StateType=SimpleNamespace(SHOWING="showing"),
        )
        self.listener = DrawerListener(
            atspi, SimpleNamespace(Error=RuntimeError), self.trigger
        )

    def label(self, application="waybar", text=f"{LABEL_MARKER}Test"):
        widget = Mock()
        widget.get_role.return_value = "label"
        widget.get_name.return_value = text
        widget.get_application.return_value.get_name.return_value = application
        return widget

    def send(self, widget, showing, event_type=SHOWING):
        self.listener.event(
            SimpleNamespace(type=event_type, detail1=showing, source=widget)
        )

    def test_initial_visible_label_ignored_then_each_reveal_triggers_once(self):
        label = self.label()
        self.send(label, True)
        self.trigger.assert_not_called()
        self.send(label, False)
        label.get_name.return_value = f"{LABEL_MARKER}87.0 Mb/s"
        self.send(label, True)
        self.send(label, True)
        self.trigger.assert_called_once()
        self.send(label, False)
        self.send(label, True)
        self.assertEqual(self.trigger.call_count, 2)

    def test_name_event_arms_hidden_label_without_triggering_on_its_own(self):
        label = self.label()
        label.get_state_set.return_value.contains.return_value = False
        self.send(label, False, NAME)
        self.trigger.assert_not_called()
        self.send(label, True)
        self.trigger.assert_called_once()

    def test_unrelated_application_or_label_never_arms(self):
        for label in (self.label(application="another app"), self.label(text="Other")):
            self.send(label, False)
            self.send(label, True)
        self.trigger.assert_not_called()


if __name__ == "__main__":
    unittest.main()
