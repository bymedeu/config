"""Remember a LibreSpeed server for repeat tests on the same local route."""

import hashlib
import json
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

SERVER_LIST = "https://librespeed.org/backend-servers/servers.php"
MAX_AGE = 24 * 60 * 60


def network_fingerprint(routes=Path("/proc/net/route")):
    try:
        defaults = []
        for line in routes.read_text().splitlines()[1:]:
            iface, destination, gateway, flags, _, _, metric, mask, *_ = line.split()
            if destination == mask == "00000000" and int(flags, 16) & 1:
                defaults.append((int(metric), iface, gateway))
        if defaults:
            return hashlib.sha256(json.dumps(sorted(defaults)).encode()).hexdigest()
    except (OSError, ValueError):
        pass
    return None


def normalize_url(url):
    if not isinstance(url, str) or not url:
        return None
    try:
        value = urlsplit(url if "://" in url else f"https:{url}")
        if value.scheme not in ("http", "https") or not value.hostname:
            return None
        if value.username is not None or value.fragment:
            return None
        return value.hostname, value.port or 443, value.path.rstrip("/"), value.query
    except ValueError:
        return None


def match_server(url, servers):
    selected = normalize_url(url)
    if selected is None or not isinstance(servers, list):
        return None
    matches = set()
    for server in servers:
        if isinstance(server, dict) and normalize_url(server.get("server")) == selected:
            server_id = server.get("id")
            if type(server_id) is int and server_id > 0:
                matches.add(server_id)
    return next(iter(matches)) if len(matches) == 1 else None


def find_server_id(url):
    if normalize_url(url) is None:
        return None
    try:
        # Keep server-list discovery optional and bound the whole request to 3 seconds.
        listing = subprocess.run(
            ["curl", "-q", "-fsS", "--max-time", "3", SERVER_LIST],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        ).stdout
        return match_server(url, json.loads(listing))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def cached_server(path, network):
    if network is None:
        return None
    try:
        entry = json.loads(path.read_text())
        if entry["network"] != network:
            return None
        if not 0 <= time.time() - entry["measured"] < MAX_AGE:
            return None
        server_id = entry["id"]
        if type(server_id) is int and server_id > 0:
            return server_id
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        pass
    return None
