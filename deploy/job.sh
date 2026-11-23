#!/bin/sh
# systemd instance "gta6_run" -> python -m autopilot --channel gta6 run
cd "$(dirname "$0")/.." && exec .venv/bin/python -m autopilot --channel "${1%%_*}" "${1#*_}"
