#!/usr/bin/env python3
"""Start Albert with the desktop theme, or toggle it on the focused workspace."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def hypr_json(command):
    return json.loads(subprocess.check_output(["hyprctl", "-j", command], text=True))


def install_theme():
    # Albert excludes symlinked INI files from its theme search.
    config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    source = config / "albert/themes/Waybar.ini"
    target = data / "albert/widgetsboxmodel/themes/Waybar.ini"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        target.unlink()
    if not target.exists() or target.read_bytes() != source.read_bytes():
        target.write_bytes(source.read_bytes())


def mapped_launcher(clients):
    return next(
        (
            client
            for client in clients
            if client["class"] == "albert" and client["mapped"]
        ),
        None,
    )


def toggle():
    # Capture keyboard focus before Qt can map onto its startup monitor.
    workspace = hypr_json("activeworkspace")
    monitor = next(m for m in hypr_json("monitors") if m["focused"])
    target = monitor["specialWorkspace"]["name"] or workspace["name"]
    clients = hypr_json("clients")
    was_open = mapped_launcher(clients) is not None
    subprocess.run(["albert", "toggle"], check=True)
    if was_open:
        return

    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        launcher = mapped_launcher(hypr_json("clients"))
        if launcher:
            selector = json.dumps("address:" + launcher["address"])
            destination = json.dumps(
                target if target.startswith("special:") else "name:" + target
            )
            code = (
                f"hl.dispatch(hl.dsp.window.move({{window={selector}, "
                f"workspace={destination}, follow=false}}))\n"
                f"hl.dispatch(hl.dsp.focus({{window={selector}}}))\n"
                f"hl.dispatch(hl.dsp.window.center({{window={selector}}}))"
            )
            subprocess.run(["hyprctl", "eval", code], check=True)
            return
        time.sleep(0.025)
    raise RuntimeError("Albert did not show a launcher window within 3 seconds")


if __name__ == "__main__":
    if sys.argv[1:] == ["--start"]:
        install_theme()
        os.execvp("albert", ["albert"])
    elif sys.argv[1:] == ["--install-theme"]:
        install_theme()
    else:
        toggle()
