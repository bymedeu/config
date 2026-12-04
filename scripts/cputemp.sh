#!/bin/sh
# Discover Intel/AMD/ARM sensors without assuming thermal-zone or hwmon numbers.
exec python3 "$(dirname "$0")/waybar-hardware.py" cpu
