#!/usr/bin/env bash
# Flash the alcohol box (ESP32 + MQ-3) from the Pi: MicroPython firmware + main.py.
#   pi/esp32-alcohol/flash.sh            first time: erase, install MicroPython, copy main.py
#   pi/esp32-alcohol/flash.sh --update   only copy a changed main.py
# Stop the DMS first if it is reading the box (it re-opens the port by itself afterwards):
#   sudo systemctl stop dms   ...   sudo systemctl start dms
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PORT="${PORT:-/dev/alcohol}"
[ -e "$PORT" ] || PORT=/dev/ttyUSB0
VENV="${VENV:-$HOME/dms-venv}"
FW_URL="https://micropython.org/resources/firmware/ESP32_GENERIC-20260824-v1.29.0.bin"
"$VENV/bin/pip" install -q esptool mpremote
if [ "${1:-}" != "--update" ]; then
  FW="$HOME/esp32/$(basename "$FW_URL")"
  mkdir -p "$HOME/esp32"
  [ -s "$FW" ] || curl -sSfL -o "$FW" "$FW_URL"
  "$VENV/bin/esptool" --port "$PORT" --baud 115200 erase-flash
  "$VENV/bin/esptool" --port "$PORT" --baud 115200 write-flash -z 0x1000 "$FW"
  sleep 3
fi
"$VENV/bin/mpremote" connect "$PORT" fs cp "$HERE/main.py" :main.py
"$VENV/bin/mpremote" connect "$PORT" reset
echo "alcohol box flashed on $PORT"
