#!/usr/bin/env python3
"""Measure Internet speed on click and display the last local result."""

import argparse
import datetime
import fcntl
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

METRICS = ("download", "upload", "ping")
STALE_AFTER = 24 * 60 * 60
CLICK = "Click to run a speed test"


def metrics(result):
    values = {key: result[key] for key in METRICS}
    for value in values.values():
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("Invalid speed test measurement")
    return values


def measure(backend, lock_fd):
    # The deadline and lock survive the Python process if it is killed mid-test.
    output = subprocess.run(
        [
            "timeout",
            "--kill-after=5s",
            "110s",
            backend,
            "--json",
            "--secure",
            "--duration",
            "6",
            "--no-icmp",
            "--telemetry-level",
            "disabled",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=True,
        timeout=120,
        pass_fds=(lock_fd,),
    ).stdout
    return metrics(json.loads(output)[0])


def read_state(path):
    try:
        state = json.loads(path.read_text())
        if not isinstance(state, dict):
            return {}
        if state.get("status") not in ("running", "ready", "failed"):
            return {}
        result = state.get("result")
        if result is not None:
            measured = result["measured"]
            if type(measured) not in (int, float) or not 0 <= measured <= time.time():
                raise ValueError("Invalid measurement time")
            state["result"] = {**metrics(result), "measured": measured}
        return state
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return {}


def save_state(path, state):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(state, file, allow_nan=False)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def run_test(cache, backend):
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    state_path = cache / "result.json"
    with (cache / "test.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        previous = read_state(state_path).get("result")
        save_state(state_path, {"status": "running", "result": previous})
        try:
            result = measure(backend, lock.fileno())
        except (
            OSError,
            subprocess.SubprocessError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            OverflowError,
        ):
            save_state(state_path, {"status": "failed", "result": previous})
        else:
            result["measured"] = time.time()
            save_state(state_path, {"status": "ready", "result": result})


def test_running(path):
    try:
        with path.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        pass
    return False


def result_status(state):
    result = state.get("result")
    problem = {
        "failed": "Speed test failed",
        "running": "Speed test was interrupted",
        "unavailable": "Install librespeed-cli to run a speed test",
    }.get(state.get("status", "none"))
    if result is None:
        tooltip = f"{problem}\n{CLICK}" if problem else CLICK
        return {
            "text": "Test",
            "tooltip": tooltip,
            "class": "error" if problem else "idle",
        }
    timestamp = datetime.datetime.fromtimestamp(
        result["measured"], tz=datetime.timezone.utc
    ).astimezone()
    measured = timestamp.strftime("%Y-%m-%d %H:%M %Z")
    stale = problem or time.time() - result["measured"] >= STALE_AFTER
    download = f"{result['download']:.1f} Mb/s"
    tooltip = [
        f"Download: {download}",
        f"Upload: {result['upload']:.1f} Mb/s",
        f"Ping: {result['ping']:.1f} ms",
        f"Measured: {measured}",
        "Click to re-test",
    ]
    if stale:
        tooltip.insert(0, f"{problem} · Stale result" if problem else "Stale result")
    return {
        "text": download,
        "tooltip": "\n".join(tooltip),
        "class": "stale" if stale else "ready",
    }


def status(cache, backend):
    if test_running(cache / "test.lock"):
        return {
            "text": "Testing…",
            "tooltip": "Internet speed test in progress",
            "class": "running",
        }
    state = read_state(cache / "result.json")
    if not backend:
        state["status"] = "unavailable"
    return result_status(state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "test"))
    args = parser.parse_args()
    cache = (
        Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        / "waybar/speedtest"
    )
    backend = shutil.which("librespeed-cli") or shutil.which(
        Path.home() / ".local/bin/librespeed-cli"
    )
    if args.action == "status":
        print(json.dumps(status(cache, backend), ensure_ascii=False))
    elif backend:
        run_test(cache, backend)


if __name__ == "__main__":
    main()
