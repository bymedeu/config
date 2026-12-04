#!/bin/sh
# Location is an explicit per-machine setting; network failures retain good data.
exec python3 "$(dirname "$0")/waybar-weather.py"
