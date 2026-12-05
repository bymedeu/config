#!/usr/bin/env python3
"""Measure Internet speed on demand and display the last local result."""

import argparse
import datetime
import fcntl
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from waybar_speedtest_hover import watch
from waybar_speedtest_server import cached_server, find_server_id, network_fingerprint

METRICS = ("download", "upload", "ping")
STALE_AFTER = 24 * 60 * 60
HOVER_COOLDOWN = 60
CLICK = "Click to run a speed test"


def metrics(result):
    values = {key: result[key] for key in METRICS}
    for value in values.values():
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("Invalid speed test measurement")
    return values


def measure(backend, lock_fd, server_id):
    # The deadline and lock survive the Python process if it is killed mid-test.
    command = [
        "timeout",
        "--kill-after=5s",
        "110s",
        backend,
        "--json",
        "--secure",
        "--duration",
        "4",
        "--no-icmp",
        "--telemetry-level",
        "disabled",
    ]
    if server_id is not None:
        command.extend(["--server", str(server_id)])
    output = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=True,
        timeout=120,
        pass_fds=(lock_fd,),
    ).stdout
    report = json.loads(output)[0]
    if not isinstance(report, dict):
        raise TypeError("Invalid speed test report")
    server = report.get("server")
    url = server.get("url") if isinstance(server, dict) else None
    return metrics(report), url


def valid_timestamp(value):
    return type(value) in (int, float) and 0 <= value <= time.time()


def read_state(path):
    try:
        state = json.loads(path.read_text())
        if not isinstance(state, dict):
            return {}
        if state.get("status") not in ("running", "ready", "failed"):
            return {}
        if not valid_timestamp(state.get("attempted")):
            state.pop("attempted", None)
        result = state.get("result")
        if result is not None:
            measured = result["measured"]
            if not valid_timestamp(measured):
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


def measure_and_save(state_path, backend, lock_fd, previous, attempted):
    state = {"status": "running", "result": previous, "attempted": attempted}
    save_state(state_path, state)
    server_path = state_path.with_name("server.json")
    network = network_fingerprint()
    server_id = cached_server(server_path, network)
    try:
        result, server_url = measure(backend, lock_fd, server_id)
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        OverflowError,
    ):
        state["status"] = "failed"
        save_state(state_path, state)
        if server_id is not None:
            server_path.unlink(missing_ok=True)
        return
    result["measured"] = time.time()
    state.update(status="ready", result=result)
    save_state(state_path, state)
    if server_id is None and network is not None:
        remember_server(server_path, network, server_url)


def remember_server(path, network, url):
    server_id = find_server_id(url)
    if server_id is not None and network == network_fingerprint():
        try:
            save_state(
                path, {"id": server_id, "measured": time.time(), "network": network}
            )
        except OSError:
            pass  # The measurement has already been saved.


def run_test(cache, backend, hover=False):
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    state_path = cache / "result.json"
    with (cache / "test.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        state = read_state(state_path)
        now = time.time()
        attempted = state.get("attempted")
        if (
            hover
            and type(attempted) in (int, float)
            and 0 <= now - attempted < HOVER_COOLDOWN
        ):
            return
        measure_and_save(state_path, backend, lock.fileno(), state.get("result"), now)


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
    state = read_state(cache / "result.json")
    if state.get("status") == "running" and test_running(cache / "test.lock"):
        return {
            "text": "Testing…",
            "tooltip": "Internet speed test in progress",
            "class": "running",
        }
    if not backend:
        state["status"] = "unavailable"
    return result_status(state)


def find_backend():
    return shutil.which("librespeed-cli") or shutil.which(
        Path.home() / ".local/bin/librespeed-cli"
    )


def watch_status(cache):
    child = None

    def emit():
        nonlocal child
        if child is not None and child.poll() is not None:
            child = None
        result = json.dumps(status(cache, find_backend()), ensure_ascii=False)
        try:
            os.write(sys.stdout.fileno(), (result + "\n").encode())
        except BrokenPipeError:
            return False
        return True

    def trigger():
        nonlocal child
        if child is not None and child.poll() is None:
            return
        try:
            child = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "test-if-stale"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            pass

    if emit():
        watch(emit, trigger)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "watch", "test", "test-if-stale"))
    args = parser.parse_args()
    cache = (
        Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        / "waybar/speedtest"
    )
    if args.action == "watch":
        watch_status(cache)
    elif args.action == "status":
        print(json.dumps(status(cache, find_backend()), ensure_ascii=False))
    elif backend := find_backend():
        run_test(cache, backend, hover=args.action == "test-if-stale")


if __name__ == "__main__":
    main()
