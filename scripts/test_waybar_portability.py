import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hardware = load("waybar-hardware")
weather = load("waybar-weather")


class Portability(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sys = Path(self.tmp.name)
        env = patch.dict(
            hardware.os.environ, {"XDG_CONFIG_HOME": str(self.sys / "config")}
        )
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, value):
        p = self.sys / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(value)

    def test_amd_sensor_moves_and_nvme_is_not_cpu(self):
        for path, value in {
            "class/hwmon/hwmon0/name": "nvme",
            "class/hwmon/hwmon0/temp1_input": "65000",
            "class/hwmon/hwmon37/name": "k10temp",
            "class/hwmon/hwmon37/temp1_label": "Tctl",
            "class/hwmon/hwmon37/temp1_input": "36500",
        }.items():
            self.write(path, value)
        self.assertEqual(hardware.cpu_temperature(self.sys), 37)

    def test_amd_die_temperature_takes_precedence_over_control_temperature(self):
        for path, value in {
            "class/hwmon/hwmon4/name": "k10temp",
            "class/hwmon/hwmon4/temp1_label": "Tctl",
            "class/hwmon/hwmon4/temp1_input": "99000",
            "class/hwmon/hwmon4/temp2_label": "Tdie",
            "class/hwmon/hwmon4/temp2_input": "74000",
        }.items():
            self.write(path, value)
        result = hardware.cpu_status(self.sys, self.sys / "proc")
        self.assertEqual(hardware.cpu_temperature(self.sys), 74)
        self.assertEqual(result["text"], "74°")
        self.assertEqual(result["class"], "normal")
        self.assertNotIn("Tctl", result["tooltip"])

    def test_amd_control_temperature_fallback_is_identified(self):
        self.write("class/hwmon/hwmon4/name", "k10temp")
        self.write("class/hwmon/hwmon4/temp1_label", "Tctl")
        self.write("class/hwmon/hwmon4/temp1_input", "81000")
        self.write("class/hwmon/hwmon4/temp2_label", "Tdie")
        self.write("class/hwmon/hwmon4/temp2_input", "unavailable")
        result = hardware.cpu_status(self.sys, self.sys / "proc")
        self.assertEqual(hardware.cpu_temperature(self.sys), 81)
        self.assertEqual(result["class"], "warning")
        self.assertIn("CPU control temperature (Tctl): 81°C", result["tooltip"])

    def test_intel_laptop_zone_still_works(self):
        self.write("class/thermal/thermal_zone11/type", "x86_pkg_temp")
        self.write("class/thermal/thermal_zone11/temp", "47000")
        self.assertEqual(hardware.cpu_temperature(self.sys), 47)

    def test_missing_sensor_is_safe(self):
        self.assertEqual(
            hardware.cpu_status(self.sys, self.sys / "proc")["class"], "unavailable"
        )

    def test_cpu_tooltip_uses_topology_and_clock_policies(self):
        self.write(
            "proc/cpuinfo",
            "\n\n".join(
                f"processor : {index}\nmodel name : AMD & Test <CPU>"
                for index in range(4)
            ),
        )
        for index in range(4):
            group = "0,1" if index < 2 else "2,3"
            self.write(
                f"devices/system/cpu/cpu{index}/topology/thread_siblings_list", group
            )
        self.write("devices/system/cpu/cpufreq/policy0/scaling_cur_freq", "1800000")
        self.write("devices/system/cpu/cpufreq/policy1/scaling_cur_freq", "3200000")
        self.write("devices/system/cpu/cpufreq/policy0/cpuinfo_max_freq", "4200000")
        self.write("class/hwmon/hwmon7/name", "k10temp")
        self.write("class/hwmon/hwmon7/temp1_input", "71000")
        result = hardware.cpu_status(self.sys, self.sys / "proc")
        self.assertEqual(result["text"], "71°")
        self.assertIn("AMD &amp; Test &lt;CPU&gt;", result["tooltip"])
        self.assertIn("Physical cores: 2", result["tooltip"])
        self.assertIn("Online logical CPUs: 4", result["tooltip"])
        self.assertIn("Reported clock: 1.80–3.20 GHz", result["tooltip"])
        self.assertIn("Hardware clock limit: 4.20 GHz", result["tooltip"])
        self.assertIn("CPU temperature: 71°C", result["tooltip"])

    def test_cpu_tooltip_without_sysfs_does_not_invent_missing_topology(self):
        self.write(
            "proc/cpuinfo", "processor : 0\nHardware : ARM board\ncpu MHz : 1500"
        )
        result = hardware.cpu_status(self.sys, self.sys / "proc")
        self.assertEqual(result["text"], "—")
        self.assertIn("ARM board", result["tooltip"])
        self.assertIn("Online logical CPUs: 1", result["tooltip"])
        self.assertIn("Reported clock: 1.50 GHz", result["tooltip"])
        self.assertNotIn("Physical cores:", result["tooltip"])
        self.assertNotIn("Hardware clock limit:", result["tooltip"])

    def test_peripheral_battery_is_not_laptop_battery(self):
        self.write("class/power_supply/hid_battery/type", "Battery")
        self.write("class/power_supply/hid_battery/scope", "Device")
        self.write("class/power_supply/hid_battery/capacity", "90")
        self.assertIsNone(hardware.battery_status(self.sys))

    def test_laptop_battery_name_and_charge_target_are_discovered(self):
        for key, value in {
            "type": "Battery",
            "capacity": "85",
            "status": "Full",
            "charge_control_end_threshold": "85",
        }.items():
            self.write("class/power_supply/BAT0/" + key, value)
        self.assertTrue(hardware.battery_status(self.sys)["text"].endswith("\n100%"))

    def battery(self, capacity="85", status="Charging"):
        for name, value in {
            "type": "Battery",
            "capacity": capacity,
            "status": status,
        }.items():
            self.write("class/power_supply/BAT1/" + name, value)

    def test_hidden_bios_limit_scales_full_and_preserves_raw_tooltip(self):
        self.battery()
        self.write("config/waybar/battery-full-capacity", "85")
        result = hardware.battery_status(self.sys)
        self.assertEqual(result["class"], ["battery", "full"])
        self.assertEqual(result["text"], "<span color='#82A55F'><b>󰁹</b></span>\n100%")
        self.assertIn("BAT1: 85%", result["tooltip"])
        self.assertIn("charge limit 85%", result["tooltip"])

    def test_charging_below_limit_keeps_charging_glyph(self):
        self.battery("42")
        self.write("config/waybar/battery-full-capacity", "85")
        result = hardware.battery_status(self.sys)
        self.assertEqual(result["text"], "󰂄\n49%")
        self.assertIn("charging", result["class"])

    def test_other_machine_has_no_assumed_85_percent_ceiling(self):
        self.battery()
        self.assertEqual(hardware.battery_status(self.sys)["text"], "󰂄\n85%")

    def test_explicit_limit_wins_over_kernel_100(self):
        self.battery()
        self.write("class/power_supply/BAT1/charge_control_end_threshold", "100")
        self.write("config/waybar/battery-full-capacity", "85")
        self.assertTrue(hardware.battery_status(self.sys)["text"].endswith("\n100%"))

    def test_invalid_override_uses_valid_kernel_fallback(self):
        self.battery()
        self.write("class/power_supply/BAT1/charge_control_end_threshold", "0")
        self.write("class/power_supply/BAT1/charge_stop_threshold", "85")
        for value in ["0", "-3", "101", "NaN", "inf", "not a number"]:
            self.write("config/waybar/battery-full-capacity", value)
            self.assertTrue(
                hardware.battery_status(self.sys)["text"].endswith("\n100%")
            )

    def test_invalid_capacity_never_crashes_the_bar(self):
        for value in ["NaN", "inf", "-1", "101", "bad"]:
            self.battery(value)
            self.assertIsNone(hardware.battery_status(self.sys))

    def test_icon_and_percentage_modules_stay_separate(self):
        for module, text in [("battery-icon", "󰂄"), ("battery-percentage", "49%")]:
            output = io.StringIO()
            with (
                patch("sys.argv", ["hardware", module]),
                patch.object(
                    hardware, "battery_status", return_value={"text": "󰂄\n49%"}
                ),
                contextlib.redirect_stdout(output),
            ):
                hardware.main()
            self.assertEqual(json.loads(output.getvalue())["text"], text)

    def test_disks_remain_separate(self):
        result = hardware.disks_status(
            [
                {
                    "kind": "SSD",
                    "path": "/",
                    "total": 100e9,
                    "used": 10e9,
                    "free": 90e9,
                },
                {
                    "kind": "HDD",
                    "path": "/data",
                    "total": 350e9,
                    "used": 70e9,
                    "free": 280e9,
                },
            ]
        )
        self.assertEqual(result["text"], "SSD\n10%\nHDD\n20%")
        self.assertIn("280.0 GB available", result["tooltip"])

    def test_laptop_has_no_phantom_hdd(self):
        result = hardware.disks_status(
            [{"kind": "SSD", "path": "/", "total": 100e9, "used": 10e9, "free": 90e9}]
        )
        self.assertNotIn("HDD", result["text"])

    def test_optional_nvidia_fields_do_not_crash(self):
        with (
            patch.object(hardware.shutil, "which", return_value="/usr/bin/nvidia-smi"),
            patch.object(
                hardware,
                "command",
                return_value="00000000:24:00.0, RTX test, N/A, 41, 12, 1000, N/A, N/A",
            ),
        ):
            self.assertEqual(hardware.gpu_status(self.sys)["text"], "GPU\n41°")

    def test_multiple_nvidia_and_drm_gpus_share_tooltip_without_pci_duplicates(self):
        self.write("devices/0000:24:00.0/vendor", "0x10de")
        self.write("devices/0000:25:00.0/vendor", "0x1002")
        self.write("devices/0000:25:00.0/gpu_busy_percent", "16")
        self.write("devices/0000:26:00.0/vendor", "0x8086")
        self.add_drm_card("card0", "0000:24:00.0")
        self.add_drm_card("card1", "0000:25:00.0")
        self.add_drm_card("card2", "0000:26:00.0")
        result = (
            "00000000:24:00.0, RTX <primary>, 25, 41, 12, 1000, 20, 40\n"
            "00000000:27:00.0, RTX secondary, 1, 45, 50, 1000, 22, 30"
        )
        with (
            patch.object(hardware.shutil, "which", return_value="/usr/bin/nvidia-smi"),
            patch.object(hardware, "command", return_value=result),
        ):
            status = hardware.gpu_status(self.sys)
        self.assertEqual(status["text"], "GPU\n25%\n41°")
        self.assertIn("RTX &lt;primary&gt;", status["tooltip"])
        self.assertIn("RTX secondary", status["tooltip"])
        self.assertIn("AMD graphics (card1)\nLoad: 16%", status["tooltip"])
        self.assertIn(
            "Intel graphics (card2)\nTelemetry unavailable", status["tooltip"]
        )
        self.assertNotIn("card0", status["tooltip"])

    def add_drm_card(self, name, address):
        path = self.sys / "class/drm" / name
        path.mkdir(parents=True)
        (path / "device").symlink_to(self.sys / "devices" / address)

    def test_nvidia_without_compact_metrics_does_not_hide_amd_readings(self):
        self.write("devices/0000:24:00.0/vendor", "0x10de")
        self.write("devices/0000:25:00.0/vendor", "0x1002")
        self.write("devices/0000:25:00.0/gpu_busy_percent", "16")
        self.add_drm_card("card0", "0000:24:00.0")
        self.add_drm_card("card1", "0000:25:00.0")
        result = "00000000:24:00.0, RTX test, [N/A], [N/A], 12, 1000, N/A, N/A"
        with (
            patch.object(hardware.shutil, "which", return_value="/usr/bin/nvidia-smi"),
            patch.object(hardware, "command", return_value=result),
        ):
            status = hardware.gpu_status(self.sys)
        self.assertEqual(status["text"], "GPU\n16%")
        self.assertIn("RTX test\nMemory: 12 / 1000 MiB", status["tooltip"])
        self.assertIn("AMD graphics (card1)\nLoad: 16%", status["tooltip"])
        self.assertNotIn("card0", status["tooltip"])

    def test_nvidia_can_use_its_drm_temperature_without_duplicate_inventory(self):
        self.write("devices/0000:24:00.0/vendor", "0x10de")
        self.write("devices/0000:24:00.0/hwmon/hwmon8/temp1_input", "53000")
        self.add_drm_card("card0", "0000:24:00.0")
        result = "00000000:24:00.0, RTX test, [N/A], [N/A], 12, 1000, N/A, N/A"
        with (
            patch.object(hardware.shutil, "which", return_value="/usr/bin/nvidia-smi"),
            patch.object(hardware, "command", return_value=result),
        ):
            status = hardware.gpu_status(self.sys)
        self.assertEqual(status["text"], "GPU\n53°")
        self.assertIn("RTX test\nMemory: 12 / 1000 MiB", status["tooltip"])
        self.assertIn("Temperature: 53°C", status["tooltip"])
        self.assertNotIn("card0", status["tooltip"])

    def test_drm_adapter_inventory_remains_visible_without_metrics(self):
        self.write("devices/0000:31:00.0/vendor", "0x8086")
        self.add_drm_card("card4", "0000:31:00.0")
        with patch.object(hardware.shutil, "which", return_value=None):
            result = hardware.gpu_status(self.sys)
        self.assertEqual(result["text"], "GPU")
        self.assertIn("Intel graphics (card4)", result["tooltip"])
        self.assertIn("Telemetry unavailable", result["tooltip"])

    def test_gpu_replacement_falls_back_to_drm(self):
        self.write("devices/0000:31:00.0/vendor", "0x1002")
        self.write("devices/0000:31:00.0/hwmon/hwmon8/temp1_input", "52000")
        self.add_drm_card("card4", "0000:31:00.0")
        with (
            patch.object(hardware.shutil, "which", return_value="/usr/bin/nvidia-smi"),
            patch.object(hardware, "command", return_value=""),
        ):
            result = hardware.gpu_status(self.sys)
        self.assertEqual(result["text"], "GPU\n52°")
        self.assertIn("AMD graphics (card4)", result["tooltip"])

    def test_unconfigured_weather_does_not_contact_services(self):
        def no_network(location):
            raise AssertionError("Network called without location setting")

        self.assertEqual(
            weather.get_weather("", self.sys / "cache.json", no_network)["class"],
            "unconfigured",
        )

    def test_weather_failure_keeps_last_good_forecast(self):
        fixture = {
            "current_condition": [
                {
                    "temp_C": "8",
                    "weatherCode": "116",
                    "weatherDesc": [{"value": "Cloudy"}],
                }
            ],
            "weather": [],
        }
        cache = self.sys / "cache.json"
        good = weather.get_weather("Test city", cache, lambda _: fixture)

        def outage(_):
            raise OSError("Offline")

        stale = weather.get_weather("Test city", cache, outage)
        self.assertEqual(stale["text"], good["text"])
        self.assertEqual(stale["class"], "stale")

    def test_empty_weather_response_is_safe(self):
        self.assertEqual(
            weather.get_weather("Test city", self.sys / "cache.json", lambda _: {})[
                "class"
            ],
            "error",
        )

    def test_changed_city_never_reuses_previous_city_cache(self):
        fixture = {"current_condition": [{"temp_C": "8", "weatherCode": "116"}]}
        cache = self.sys / "cache.json"
        weather.get_weather("First city", cache, lambda _: fixture)

        def outage(_):
            raise OSError("Offline")

        self.assertEqual(
            weather.get_weather("Other city", cache, outage)["class"], "error"
        )

    def test_unwritable_cache_does_not_hide_fresh_weather(self):
        fixture = {"current_condition": [{"temp_C": "8", "weatherCode": "116"}]}
        with patch.object(weather, "atomic_json", side_effect=OSError("Read only")):
            self.assertEqual(
                weather.get_weather("City", self.sys / "cache.json", lambda _: fixture)[
                    "class"
                ],
                "weather",
            )

    def test_machine_without_gpu_telemetry_hides_gpu_widget(self):
        with patch.object(hardware.shutil, "which", return_value=None):
            self.assertEqual(hardware.gpu_status(self.sys)["text"], "")


if __name__ == "__main__":
    unittest.main()
