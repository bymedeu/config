#!/usr/bin/env python3
"""Cached wttr.in weather without a separately compiled helper or location service."""

import argparse
import datetime
import hashlib
import html
import json
import os
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path


def weather_icon(code):
    if code == 113:
        icon = "󰖙"
    elif code in (116, 119):
        icon = "󰖕"
    elif code in (122, 143, 248, 260):
        icon = "󰖐"
    elif code in (200, 386, 389, 392, 395):
        icon = "󰖓"
    elif code in (
        179,
        182,
        185,
        227,
        230,
        281,
        284,
        311,
        314,
        317,
        320,
        323,
        326,
        329,
        332,
        335,
        338,
        350,
        362,
        365,
        368,
        371,
        374,
        377,
    ):
        icon = "󰖘"
    else:
        icon = "󰖗"
    return icon


def format_weather(data):
    current = data["current_condition"][0]
    temperature = int(current["temp_C"])
    code = int(current["weatherCode"])
    icon = weather_icon(code)
    description = (
        current.get("lang_fr") or current.get("weatherDesc") or [{"value": ""}]
    )
    area = data.get("nearest_area") or [{}]
    city = (area[0].get("areaName") or [{"value": "Météo"}])[0]["value"]
    lines = [
        city,
        description[0]["value"],
        f"{temperature}°C · ressenti {current.get('FeelsLikeC', temperature)}°C",
        f"Vent {current.get('windspeedKmph', '?')} km/h · humidité {current.get('humidity', '?')}%",
    ]
    for day in data.get("weather", [])[:3]:
        date = datetime.date.fromisoformat(day["date"]).strftime("%d/%m")
        lines.append(f"{date} : {day['mintempC']}° / {day['maxtempC']}°C")
    lines.extend(["", "Source : wttr.in", "Cliquer pour actualiser"])
    return {
        "text": f'{icon}\n<span size="small">{temperature}°</span>',
        "tooltip": html.escape("\n".join(lines)),
        "class": "weather",
    }


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(value, f, ensure_ascii=False)
        temporary = Path(f.name)
    temporary.replace(path)


def get_weather(location, cache, fetch):
    if not location:
        return {
            "text": "󰖐\n—",
            "tooltip": "Choisir une ville ou activer la localisation automatique pour la météo.",
            "class": "unconfigured",
        }
    # Separate locations never reuse one another's stale forecast.
    key = hashlib.sha256(location.encode()).hexdigest()[:16]
    cache = cache.with_name(cache.stem + "-" + key + cache.suffix)
    try:
        result = format_weather(fetch(location))
    except (OSError, ValueError, KeyError, TypeError, IndexError, TimeoutError):
        try:
            result = json.loads(cache.read_text())
            if not isinstance(result.get("text"), str) or not isinstance(
                result.get("tooltip"), str
            ):
                raise TypeError("Invalid cache")
            result["class"] = "stale"
            result["tooltip"] = "Données météo en cache\n\n" + result["tooltip"]
            return result
        except (OSError, ValueError, TypeError, AttributeError):
            return {
                "text": "󰖐\n—",
                "tooltip": "Météo temporairement indisponible",
                "class": "error",
            }
    try:
        atomic_json(cache, result)
    except OSError:
        pass  # Fresh telemetry remains useful even when caching is unavailable.
    return result


def fetch_weather(location):
    # "auto" deliberately delegates approximate IP location to the weather
    # provider. It is never enabled implicitly on a fresh machine.
    place = "" if location == "auto" else urllib.parse.quote(location, safe=",")
    request = urllib.request.Request(
        "https://wttr.in/" + place + "?format=j1&lang=fr",
        headers={"User-Agent": "Waybar-weather/1.0"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--configure",
        metavar="CITY_OR_AUTO",
        help="Enable weather for this city, coordinates, or explicit auto IP location.",
    )
    args = parser.parse_args()
    config = (
        Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        / "waybar/weather-location"
    )
    if args.configure is not None:
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(args.configure.strip() + "\n")
        config.chmod(0o600)
        return
    location = os.environ.get("WAYBAR_WEATHER_LOCATION", "").strip()
    if not location:
        try:
            location = config.read_text().strip()
        except OSError:
            pass
    cache = (
        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        / "waybar/weather.json"
    )
    print(json.dumps(get_weather(location, cache, fetch_weather), ensure_ascii=False))


if __name__ == "__main__":
    main()
