#!/usr/bin/env python3
"""Waybar telemetry that discovers the current machine instead of fixed device IDs."""

import argparse
import collections
import csv
import html
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def number(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def command(args):
    try:
        return subprocess.check_output(
            args, text=True, stderr=subprocess.DEVNULL, timeout=4
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def hwmon_cpu_sensors(sys):
    hwmons = sorted((sys / "class/hwmon").glob("hwmon*"))
    sensors = []
    for driver in ("k10temp", "zenpower", "coretemp"):
        for hwmon in hwmons:
            if read(hwmon / "name") != driver:
                continue
            for sensor in sorted(hwmon.glob("temp*_input")):
                label = read(sensor.with_name(sensor.name.replace("_input", "_label")))
                sensors.append((sensor, label))
    priority = {"Tdie": 0, "Package id 0": 1, "Tctl": 2}
    return sorted(sensors, key=lambda entry: priority.get(entry[1], 3))


def sensor_temperature(sensor):
    value = number(read(sensor))
    if value is not None and -20000 <= value <= 150000:
        return int(value / 1000 + 0.5)
    return None


def cpu_temperature_reading(sys):
    for sensor, label in hwmon_cpu_sensors(sys):
        temperature = sensor_temperature(sensor)
        if temperature is not None:
            return temperature, label
    for kind in ("x86_pkg_temp", "TCPU", "TCPU_PCI", "cpu-thermal", "soc_thermal"):
        for zone in sorted((sys / "class/thermal").glob("thermal_zone*")):
            if read(zone / "type") == kind:
                temperature = sensor_temperature(zone / "temp")
                if temperature is not None:
                    return temperature, ""
    return None, ""


def cpu_temperature(sys=Path("/sys")):
    temperature, _ = cpu_temperature_reading(sys)
    return temperature


def cpu_records(proc):
    return [
        {
            key.strip(): value.strip()
            for line in block.splitlines()
            for key, separator, value in [line.partition(":")]
            if separator
        }
        for block in read(proc / "cpuinfo").split("\n\n")
    ]


def online_cpus(sys):
    return [
        cpu
        for cpu in (sys / "devices/system/cpu").glob("cpu[0-9]*")
        if re.fullmatch(r"cpu\d+", cpu.name) and read(cpu / "online") != "0"
    ]


def physical_core_count(cpus, records):
    topology = [read(cpu / "topology/thread_siblings_list") for cpu in cpus]
    if topology and all(topology):
        return len(set(topology))
    pairs = [(record.get("physical id"), record.get("core id")) for record in records]
    if pairs and all(None not in pair for pair in pairs):
        return len(set(pairs))
    return None


def frequency_range(values, divisor):
    speeds = [
        value / divisor
        for value in map(number, values)
        if value is not None and math.isfinite(value) and value > 0
    ]
    if not speeds:
        return None
    low, high = f"{min(speeds):.2f}", f"{max(speeds):.2f}"
    return f"{low} GHz" if low == high else f"{low}–{high} GHz"


def cpu_clock_details(sys, processors):
    lines = []
    policies = list((sys / "devices/system/cpu/cpufreq").glob("policy*"))
    frequency = frequency_range((read(p / "scaling_cur_freq") for p in policies), 1e6)
    if frequency is None:
        frequency = frequency_range(
            (record.get("cpu MHz") for record in processors), 1e3
        )
    if frequency:
        lines.append(f"Reported clock: {frequency}")
    maximum = frequency_range((read(p / "cpuinfo_max_freq") for p in policies), 1e6)
    if maximum:
        lines.append(f"Hardware clock limit: {maximum}")
    return lines


def cpu_details(sys, proc, temperature, sensor_label):
    records = cpu_records(proc)
    model = next(
        (
            record[key]
            for key in ("model name", "Hardware")
            for record in records
            if record.get(key)
        ),
        "CPU",
    )
    processors = [record for record in records if record.get("processor", "").isdigit()]
    cpus = online_cpus(sys)
    logical = len(processors) or len(cpus)
    physical = physical_core_count(cpus, processors)
    lines = [model]
    if physical:
        lines.append(f"Physical cores: {physical}")
    if logical:
        lines.append(f"Online logical CPUs: {logical}")
    lines.extend(cpu_clock_details(sys, processors))
    thermal = cpu_thermal_detail(temperature, sensor_label)
    lines.extend([thermal, "Click to open htop"])
    return html.escape("\n".join(lines))


def cpu_thermal_detail(temperature, sensor_label):
    if temperature is None:
        return "CPU temperature sensor unavailable"
    if sensor_label == "Tctl":
        return f"CPU control temperature (Tctl): {temperature}°C"
    return f"CPU temperature: {temperature}°C"


def cpu_status(sys=Path("/sys"), proc=Path("/proc")):
    temperature, sensor_label = cpu_temperature_reading(sys)
    tooltip = cpu_details(sys, proc, temperature, sensor_label)
    if temperature is None:
        return {"text": "—", "tooltip": tooltip, "class": "unavailable"}
    state = (
        "critical"
        if temperature >= 95
        else "warning"
        if temperature >= 80
        else "normal"
    )
    return {"text": f"{temperature}°", "tooltip": tooltip, "class": state}


def battery_limit_override(limit_file=None):
    if limit_file is None:
        config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        limit_file = config / "waybar/battery-full-capacity"
    value = number(read(limit_file))
    return value if value is not None and 0 < value <= 100 else None


def battery_charge_limit(supply, override):
    values = [override] + [
        number(read(supply / name))
        for name in ("charge_control_end_threshold", "charge_stop_threshold")
    ]
    return next((v for v in values if v is not None and 0 < v <= 100), 100)


def battery_readings(sys, override=None):
    for supply in sorted((sys / "class/power_supply").glob("*")):
        if read(supply / "type") != "Battery" or read(supply / "scope") == "Device":
            continue
        capacity = number(read(supply / "capacity"))
        if capacity is None or not 0 <= capacity <= 100:
            continue
        target = battery_charge_limit(supply, override)
        display = min(100, max(0, round(capacity * 100 / target)))
        status = read(supply / "status")
        yield (
            display,
            f"{supply.name}: {capacity:g}% · {status}"
            + (f" · charge limit {target:g}%" if target < 100 else ""),
            status,
        )


def battery_state(percentage, charging):
    if percentage >= 100:
        return "full"
    if charging:
        return "charging"
    return "critical" if percentage < 8 else "warning" if percentage < 16 else "normal"


def battery_icon(percentage, state):
    icons = ["󰁻", "󰁼", "󰁾", "󰂀", "󰂂", "󰁹"]
    if state == "full":
        return "<span color='#82A55F'><b>󰁹</b></span>"
    if state == "charging":
        return "󰂄"
    return icons[min(len(icons) - 1, percentage * len(icons) // 101)]


def battery_status(sys=Path("/sys"), limit_file=None):
    batteries = list(battery_readings(sys, battery_limit_override(limit_file)))
    if not batteries:
        return None
    percentage = round(sum(b[0] for b in batteries) / len(batteries))
    charging = any(b[2] == "Charging" for b in batteries)
    state = battery_state(percentage, charging)
    return {
        "text": f"{battery_icon(percentage, state)}\n{percentage}%",
        "tooltip": "\n".join(b[1] for b in batteries),
        "class": ["battery", state],
    }


def gpu_text(usage, temperature):
    if usage is None and temperature is None:
        return ""
    return (
        "GPU"
        + (f"\n{usage:.0f}%" if usage is not None else "")
        + (f"\n{temperature:.0f}°" if temperature is not None else "")
    )


def pci_address(name):
    if re.fullmatch(r"[a-fA-F0-9]+:[a-fA-F0-9]{2}:[a-fA-F0-9]{2}\.[0-7]", name):
        domain, bus, slot = name.lower().split(":")
        return f"{int(domain, 16):04x}:{bus}:{slot}"
    return None


def nvidia_statuses():
    raw = command(
        [
            "nvidia-smi",
            "--query-gpu=pci.bus_id,name,utilization.gpu,temperature.gpu,memory.used,memory.total,power.draw,fan.speed",
            "--format=csv,noheader,nounits",
        ]
    )
    for row in csv.reader(raw.splitlines(), skipinitialspace=True):
        if len(row) == 8:
            address, *values = row
            yield pci_address(address), nvidia_status(values)


def nvidia_status(values):
    name, usage, temp, used, total, watts, fan = values
    usage, temp = number(usage), number(temp)
    tooltip = f"{name}\nLoad: {usage:g}%" if usage is not None else name
    tooltip += f"\nTemperature: {temp:g}°C" if temp is not None else ""
    tooltip += f"\nMemory: {used} / {total} MiB\nPower: {watts} W"
    fan_value = number(fan)
    if fan_value is not None:
        tooltip += f"\nFan command: {fan_value:g}% (driver reported)"
    state = nvidia_temperature_state(temp, fan_value)
    if state != "normal":
        tooltip += "\nHigh temperature: check cooling and fan operation."
    return {"text": gpu_text(usage, temp), "tooltip": tooltip, "class": ["gpu", state]}


def nvidia_temperature_state(temp, fan_value):
    if temp is not None and temp >= 90:
        return "critical"
    if temp is not None and (temp >= 80 or (temp >= 65 and fan_value == 0)):
        return "warning"
    return "normal"


def drm_name(card, device):
    vendor = read(device / "vendor").lower()
    name = {"0x1002": "AMD", "0x8086": "Intel", "0x10de": "NVIDIA"}.get(vendor)
    return f"{name} graphics ({card.name})" if name else f"Graphics adapter {card.name}"


def drm_status(card):
    device = card / "device"
    usage = number(read(device / "gpu_busy_percent"))
    temperatures = [
        number(read(p)) for p in sorted((device / "hwmon").glob("hwmon*/temp1_input"))
    ]
    temperature = next((t / 1000 for t in temperatures if t is not None), None)
    name = drm_name(card, device)
    if usage is None and temperature is None:
        return {"text": "", "tooltip": f"{name}\nTelemetry unavailable", "class": "gpu"}
    details = name
    if usage is not None:
        details += f"\nLoad: {usage:g}%"
    if temperature is not None:
        details += f"\nTemperature: {temperature:g}°C"
    return {"text": gpu_text(usage, temperature), "tooltip": details, "class": "gpu"}


def drm_statuses(sys, seen):
    for card in sorted((sys / "class/drm").glob("card*")):
        device = card / "device"
        if not re.fullmatch(r"card\d+", card.name) or not device.is_dir():
            continue
        address = pci_address(device.resolve().name)
        if address in seen:
            continue
        if address:
            seen.add(address)
        yield address, drm_status(card)


def combine_gpu_statuses(sys, nvidia):
    complete, missing = set(), {}
    for address, result in nvidia:
        if address is None:
            continue
        if result["text"]:
            complete.add(address)
        else:
            missing[address] = result
    adapters = [result for _, result in nvidia]
    for address, drm in drm_statuses(sys, complete):
        if address not in missing:
            adapters.append(drm)
            continue
        if drm["text"]:
            original = missing[address]
            original["text"] = drm["text"]
            original["tooltip"] += "\n" + drm["tooltip"].partition("\n")[2]
    return adapters


def gpu_status(sys=Path("/sys")):
    nvidia = list(nvidia_statuses()) if shutil.which("nvidia-smi") else []
    adapters = combine_gpu_statuses(sys, nvidia)
    primary = next((adapter for adapter in adapters if adapter["text"]), None)
    if primary is None and adapters:
        primary = adapters[0]
        primary["text"] = "GPU"
    if primary is None:
        return {"text": "", "tooltip": "", "class": "unavailable"}
    primary["tooltip"] = html.escape(
        "\n\n".join(adapter["tooltip"] for adapter in adapters)
    )
    return primary


def flatten(nodes, children="children"):
    for node in nodes:
        yield node
        yield from flatten(node.get(children) or [], children)


def storage_kind(source):
    raw = command(
        [
            "lsblk",
            "--json",
            "--tree",
            "--inverse",
            "-o",
            "PATH,ROTA,RM,TRAN",
            source.split("[")[0],
        ]
    )
    try:
        nodes = list(flatten(json.loads(raw)["blockdevices"]))
    except (ValueError, KeyError):
        return "SYS", False
    removable = any(n.get("rm") or n.get("tran") == "usb" for n in nodes)
    rotational = [n.get("rota") for n in nodes if n.get("rota") is not None]
    return ("HDD" if any(rotational) else "SSD" if rotational else "SYS"), removable


def include_filesystem(row):
    path = row["target"]
    return path == "/" or (
        row["fstype"] in {"ext4", "btrfs", "xfs", "f2fs", "bcachefs", "zfs"}
        and not path.startswith(("/run/", "/var/lib/docker/", "/var/lib/containers/"))
    )


def disk_volumes():
    try:
        rows = list(
            flatten(
                json.loads(
                    command(["findmnt", "--json", "-o", "TARGET,SOURCE,FSTYPE,UUID"])
                )["filesystems"]
            )
        )
    except (ValueError, KeyError):
        return []
    rows.sort(key=lambda row: (row["target"] != "/", row["target"]))
    seen, volumes = set(), []
    for row in rows:
        path = row["target"]
        if not include_filesystem(row):
            continue
        try:
            st, vfs = os.stat(path), os.statvfs(path)
        except OSError:
            continue
        identity = row.get("uuid") or st.st_dev
        if identity in seen or not vfs.f_blocks:
            continue
        kind, removable = storage_kind(row["source"])
        if removable and path != "/":
            continue
        seen.add(identity)
        total = vfs.f_blocks * vfs.f_frsize
        used = (vfs.f_blocks - vfs.f_bfree) * vfs.f_frsize
        free = vfs.f_bavail * vfs.f_frsize
        volumes.append(
            {"path": path, "kind": kind, "total": total, "used": used, "free": free}
        )
    return volumes


def disks_status(volumes):
    if not volumes:
        return {
            "text": "DISK\n—",
            "tooltip": "Filesystem information unavailable",
            "class": "unavailable",
        }
    counts = collections.Counter(v["kind"] for v in volumes)
    indexes = collections.Counter()
    labels, details = [], []
    for v in volumes:
        kind = v["kind"]
        indexes[kind] += 1
        label = kind + (str(indexes[kind]) if counts[kind] > 1 else "")
        percentage = round(v["used"] * 100 / v["total"])
        labels.append(f"{label}\n{percentage}%")
        details.append(
            f"{label} · {v['path']}\n{v['used'] / 1e9:.1f} / {v['total'] / 1e9:.1f} GB used\n{v['free'] / 1e9:.1f} GB available"
        )
    return {
        "text": "\n".join(labels),
        "tooltip": "\n\n".join(details),
        "class": "disks",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "module",
        choices=(
            "cpu",
            "power",
            "battery",
            "battery-icon",
            "battery-percentage",
            "gpu",
            "disks",
        ),
    )
    args = parser.parse_args()
    if args.module == "cpu":
        result = cpu_status()
    elif args.module == "power":
        result = battery_status() or gpu_status()
    elif args.module.startswith("battery"):
        result = battery_status() or {"text": "", "tooltip": "", "class": "absent"}
        if result["text"] and args.module != "battery":
            lines = result["text"].splitlines()
            result["text"] = (
                lines[0]
                if args.module == "battery-icon"
                else lines[1].removesuffix("%")
            )
    elif args.module == "gpu":
        result = gpu_status()
    else:
        result = disks_status(disk_volumes())
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
