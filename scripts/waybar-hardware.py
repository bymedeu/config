#!/usr/bin/env python3
"""Waybar telemetry that discovers the current machine instead of fixed device IDs."""

import argparse
import collections
import json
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


def cpu_temperature(sys=Path("/sys")):
    hwmons = sorted((sys / "class/hwmon").glob("hwmon*"))
    for driver in ("k10temp", "zenpower", "coretemp"):
        for hwmon in hwmons:
            if read(hwmon / "name") != driver:
                continue
            sensors = list(hwmon.glob("temp*_input"))
            preferred = ("Tctl", "Tdie", "Package id 0")
            sensors.sort(
                key=lambda p: (
                    read(p.with_name(p.name.replace("_input", "_label")))
                    not in preferred,
                    p.name,
                )
            )
            for sensor in sensors:
                value = number(read(sensor))
                if value is not None and -20000 <= value <= 150000:
                    return int(value / 1000 + 0.5)
    for kind in ("x86_pkg_temp", "TCPU", "TCPU_PCI", "cpu-thermal", "soc_thermal"):
        for zone in sorted((sys / "class/thermal").glob("thermal_zone*")):
            if read(zone / "type") == kind:
                value = number(read(zone / "temp"))
                if value is not None and -20000 <= value <= 150000:
                    return int(value / 1000 + 0.5)
    return None


def cpu_status(sys=Path("/sys")):
    temperature = cpu_temperature(sys)
    if temperature is None:
        return {
            "text": "—",
            "tooltip": "CPU temperature sensor unavailable",
            "class": "unavailable",
        }
    state = (
        "critical"
        if temperature >= 95
        else "warning"
        if temperature >= 80
        else "normal"
    )
    return {
        "text": f"{temperature}°",
        "tooltip": f"CPU package: {temperature}°C · Click to open htop",
        "class": state,
    }


def battery_status(sys=Path("/sys")):
    batteries = []
    for supply in sorted((sys / "class/power_supply").glob("*")):
        if read(supply / "type") != "Battery" or read(supply / "scope") == "Device":
            continue
        capacity = number(read(supply / "capacity"))
        if capacity is None:
            continue
        threshold = number(read(supply / "charge_control_end_threshold"))
        if threshold is None:
            threshold = number(read(supply / "charge_stop_threshold"))
        target = threshold if threshold is not None and 0 < threshold <= 100 else 100
        display = min(100, max(0, round(capacity * 100 / target)))
        status = read(supply / "status")
        batteries.append(
            (
                display,
                f"{supply.name}: {capacity:g}% · {status}"
                + (f" · charge limit {target:g}%" if target < 100 else ""),
                status,
            )
        )
    if not batteries:
        return None
    percentage = round(sum(b[0] for b in batteries) / len(batteries))
    charging = any(b[2] == "Charging" for b in batteries)
    state = (
        "charging"
        if charging
        else "critical"
        if percentage < 8
        else "warning"
        if percentage < 16
        else "normal"
    )
    return {
        "text": f"BAT\n{percentage}%",
        "tooltip": "\n".join(b[1] for b in batteries),
        "class": ["battery", state],
    }


def gpu_status(sys=Path("/sys")):
    if shutil.which("nvidia-smi"):
        raw = command(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total,power.draw,fan.speed",
                "--format=csv,noheader,nounits",
            ]
        )
        lines = [line.split(", ") for line in raw.splitlines()]
        if lines and len(lines[0]) == 7:
            name, usage, temp, used, total, watts, fan = lines[0]
            usage, temp = number(usage), number(temp)
            text = (
                "GPU"
                + (f"\n{usage:.0f}%" if usage is not None else "")
                + (f"\n{temp:.0f}°" if temp is not None else "")
            )
            tooltip = f"{name}\nLoad: {usage:g}%" if usage is not None else name
            tooltip += f"\nTemperature: {temp:g}°C" if temp is not None else ""
            tooltip += f"\nMemory: {used} / {total} MiB\nPower: {watts} W"
            fan_value = number(fan)
            if fan_value is not None:
                tooltip += f"\nFan command: {fan_value:g}% (driver reported)"
            state = (
                "critical"
                if temp is not None and temp >= 90
                else "warning"
                if temp is not None and (temp >= 80 or (temp >= 65 and fan_value == 0))
                else "normal"
            )
            if state != "normal":
                tooltip += "\nHigh temperature: check cooling and fan operation."
            return {"text": text, "tooltip": tooltip, "class": ["gpu", state]}
    for card in sorted((sys / "class/drm").glob("card*")):
        if not re.fullmatch(r"card\d+", card.name):
            continue
        device = card / "device"
        if not device.is_dir():
            continue
        usage = number(read(device / "gpu_busy_percent"))
        temperatures = [
            number(read(p)) for p in (device / "hwmon").glob("hwmon*/temp1_input")
        ]
        temperature = next((t / 1000 for t in temperatures if t is not None), None)
        text = (
            "GPU"
            + (f"\n{usage:.0f}%" if usage is not None else "")
            + (f"\n{temperature:.0f}°" if temperature is not None else "")
        )
        details = f"Graphics adapter {card.name}"
        if usage is not None:
            details += f"\nLoad: {usage:g}%"
        if temperature is not None:
            details += f"\nTemperature: {temperature:g}°C"
        if usage is None and temperature is None:
            details += "\nThis driver does not expose GPU telemetry."
        return {"text": text, "tooltip": details, "class": "gpu"}
    temperature = cpu_temperature(sys)
    return {
        "text": "CPU" + (f"\n{temperature}°" if temperature is not None else ""),
        "tooltip": "No battery or graphics telemetry available; showing CPU status.",
        "class": "cpu",
    }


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
        if path != "/" and (
            row["fstype"] not in {"ext4", "btrfs", "xfs", "f2fs", "bcachefs", "zfs"}
            or path.startswith(("/run/", "/var/lib/docker/", "/var/lib/containers/"))
        ):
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
    parser.add_argument("module", choices=("cpu", "power", "battery", "gpu", "disks"))
    args = parser.parse_args()
    if args.module == "cpu":
        result = cpu_status()
    elif args.module == "power":
        result = battery_status() or gpu_status()
    elif args.module == "battery":
        result = battery_status() or {"text": "", "tooltip": "", "class": "absent"}
    elif args.module == "gpu":
        result = gpu_status()
    else:
        result = disks_status(disk_volumes())
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
