#!/usr/bin/env python3
"""Synchronize Wayland text selections without a clipboard feedback loop."""

import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys


def lock_file(name):
    display = Path(os.environ["WAYLAND_DISPLAY"]).name
    return Path(os.environ["XDG_RUNTIME_DIR"]) / f"clipboard-sync-{display}-{name}.lock"


def read_selection(selection):
    command = ["wl-paste", "--no-newline", "--type", "text"]
    if selection == "primary":
        command.append("--primary")
    result = subprocess.run(command, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=3)
    return result.stdout if result.returncode == 0 else None


def synchronize(source, data):
    target = "clipboard" if source == "primary" else "primary"
    with lock_file("update").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # Discard an event superseded while its handler was waiting.
        if read_selection(source) != data:
            return
        # Mirrored events are already equal: do not take ownership again.
        if read_selection(target) == data:
            return
        command = ["wl-copy", "--type", "text/plain;charset=utf-8"]
        if target == "primary":
            command.append("--primary")
        if os.environ.get("CLIPBOARD_STATE") == "sensitive":
            command.append("--sensitive")
        subprocess.run(command, input=data, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=3, check=True)


def main():
    if len(sys.argv) == 2:
        data = sys.stdin.buffer.read()
        # Losing a selection (e.g. closing a window) should not erase a copy.
        if os.environ.get("CLIPBOARD_STATE") not in ("nil", "clear"):
            synchronize(sys.argv[1], data)
        return

    with lock_file("daemon").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return

        # Prefer the regular clipboard when starting with different contents.
        data = read_selection("clipboard")
        if data is not None:
            synchronize("clipboard", data)
        children = []

        def stop(*_):
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        try:
            for selection in ("clipboard", "primary"):
                command = ["wl-paste", "--type", "text"]
                if selection == "primary":
                    command.append("--primary")
                command += ["--watch", sys.executable, str(Path(__file__).resolve()), selection]
                children.append(subprocess.Popen(command))
            children[0].wait()
        finally:
            for child in children:
                if child.poll() is None:
                    child.terminate()
            for child in children:
                child.wait()


if __name__ == "__main__":
    try:
        main()
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        print(f"clipboard-sync: {error}", file=sys.stderr)
        sys.exit(1)
