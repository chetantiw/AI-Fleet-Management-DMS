#!/usr/bin/env bash
# Flash the alcohol box (ESP32 + MQ-3) from the Pi: MicroPython firmware + main.py.
#   pi/esp32-alcohol/flash.sh            first time: erase, install MicroPython, copy main.py
#   pi/esp32-alcohol/flash.sh --update   only copy a changed main.py
# Stop the DMS first: it holds /dev/alcohol and the flash fails with "multiple access on port".
#   sudo systemctl stop dms; pi/esp32-alcohol/flash.sh; sudo systemctl start dms
# Unplug the MQ-3's 5V wire while flashing, and power the Pi from a 5 A supply (or set
# PSU_MAX_CURRENT=5000 in the bootloader EEPROM): with the Pi 5's 600 mA USB limit the ESP32
# browns out during flash writes.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
VENV="${VENV:-$HOME/dms-venv}"
# The board's own name, independent of ttyUSB numbering (the EC200 modem takes several ttyUSB ports
# and they move after each modem reset). CH340 DevKit first, then CP2102, then /dev/alcohol.
if [ -z "${PORT:-}" ]; then
  for p in /dev/serial/by-id/usb-1a86_USB_Serial* /dev/serial/by-id/usb-Silicon_Labs_CP210* /dev/alcohol; do
    [ -e "$p" ] && { PORT="$p"; break; }
  done
fi
[ -n "${PORT:-}" ] && [ -e "$PORT" ] || { echo "ESP32 not found on USB (set PORT=...)"; exit 1; }
echo "alcohol box on $PORT"
FW_URL="https://micropython.org/resources/firmware/ESP32_GENERIC-20260824-v1.29.0.bin"
"$VENV/bin/pip" install -q esptool pyserial

if [ "${1:-}" != "--update" ]; then
  FW="$HOME/esp32/$(basename "$FW_URL")"
  mkdir -p "$HOME/esp32"
  [ -s "$FW" ] || curl -sSfL -o "$FW" "$FW_URL"
  # Automatic bootloader entry (RTS/DTR) works on most DevKits once the board has enough power;
  # if it does not, wait for it by hand: hold BOOT, tap EN, release BOOT.
  if ! "$VENV/bin/esptool" --port "$PORT" --baud 115200 --connect-attempts 4 erase-flash; then
    echo ">>> Automatic entry failed. Now: hold BOOT, tap EN, release BOOT. Waiting up to 5 min..."
    timeout 300 "$VENV/bin/esptool" --port "$PORT" --baud 115200 --before no-reset --after no-reset \
      --connect-attempts 0 erase-flash
  fi
  "$VENV/bin/esptool" --port "$PORT" --baud 460800 --before default-reset --after hard-reset \
      write-flash -z 0x1000 "$FW" \
    || "$VENV/bin/esptool" --port "$PORT" --baud 115200 --before no-reset --after hard-reset \
      write-flash -z 0x1000 "$FW"
  sleep 8                              # first boot creates the file system
fi
# mpremote times out on CH340 boards; upload_main.py copies slowly and checks the size.
"$VENV/bin/python" -I "$HERE/upload_main.py" "$PORT" "$HERE/main.py"
echo "alcohol box flashed on $PORT"
