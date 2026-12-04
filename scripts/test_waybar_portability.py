import importlib.util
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

    def test_intel_laptop_zone_still_works(self):
        self.write("class/thermal/thermal_zone11/type", "x86_pkg_temp")
        self.write("class/thermal/thermal_zone11/temp", "47000")
        self.assertEqual(hardware.cpu_temperature(self.sys), 47)

    def test_missing_sensor_is_safe(self):
        self.assertEqual(hardware.cpu_status(self.sys)["class"], "unavailable")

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
        self.assertEqual(hardware.battery_status(self.sys)["text"], "BAT\n100%")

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
                return_value="RTX test, N/A, 41, 12, 1000, N/A, N/A",
            ),
        ):
            self.assertEqual(hardware.gpu_status(self.sys)["text"], "GPU\n41°")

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
