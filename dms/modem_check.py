#!/usr/bin/env python3
"""
Find a Quectel LTE modem with GNSS (EC200 / EC25 family) on USB and check it:
which port takes AT commands, which port streams GPS (NMEA), SIM, signal, network, GPS fix.
Prints the "gnss" setting to put in dms/device.json.

  dms modem                       (stop the DMS first if it is running: dms stop)
  dms modem --apply               also writes the gnss setting into dms/device.json
"""
import glob
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import serial  # noqa: E402
from gnss import at_commands  # noqa: E402


def sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as e:
        return str(e)


def stable_name(port):
    """A name for the port that survives renumbering: the udev rule's /dev/ec200-* link if there is one,
    else /dev/serial/by-id/..., else the port itself."""
    real = os.path.realpath(port)
    for link in ["/dev/ec200-gnss", "/dev/ec200-at"] + sorted(glob.glob("/dev/serial/by-id/*")):
        if os.path.exists(link) and os.path.realpath(link) == real:
            return link
    return port


def answers_at(port):
    try:
        r = at_commands(port, ["AT"], wait=1.0)
        return "OK" in r.get("AT", "")
    except Exception:
        return False


def nmea_lines(port, secs=4.0):
    lines = []
    try:
        with serial.Serial(port, 115200, timeout=0.5) as s:
            t_end = time.time() + secs
            while time.time() < t_end and len(lines) < 6:
                ln = s.readline().decode("ascii", errors="ignore").strip()
                if ln.startswith("$G") and "*" in ln:
                    lines.append(ln)
    except Exception:
        pass
    return lines


def main():
    print("USB modem:", sh("lsusb | grep -i -E '2c7c|quectel'") or "no Quectel device in lsusb (check the USB cable / power)")
    ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
    print("serial ports:", ports or "none")
    mm = sh("systemctl is-active ModemManager")
    print("ModemManager:", mm, "(it can hold the modem's ports; if a port is busy: sudo systemctl stop ModemManager)"
          if mm == "active" else "")
    if not ports:
        return 1
    at = [p for p in ports if answers_at(p)]
    print("ports answering AT:", at or "none")
    if not at:
        return 1
    atp = at[-1] if len(at) > 1 else at[0]
    info = at_commands(atp, ["ATI", "AT+CPIN?", "AT+CSQ", "AT+COPS?", "AT+QGPS?", "AT+QGPS=1"], wait=2.0)
    for k, v in info.items():
        print(f"  {k:10s} {v}")
    print("  (CSQ: first number 10-31 is usable signal, 99 = none.  QGPS=1 'ERROR'/504 = GPS already on)")
    print("waiting 3 s for GPS output ...", flush=True)
    time.sleep(3)
    nmea_port = None
    for p in ports:
        if p in at and len(at) > 1 and p == atp:
            continue
        ln = nmea_lines(p)
        if ln:
            nmea_port = p
            print(f"GPS (NMEA) data on {p}:")
            for x in ln[:4]:
                print("  ", x)
            break
    if not nmea_port:
        print("no NMEA lines found on any port yet; GPS may need a minute after AT+QGPS=1, then run again")
        return 1
    loc = at_commands(atp, ["AT+QGPSLOC=2"], wait=2.0).get("AT+QGPSLOC=2", "")
    print("GPS position:", loc, "  (CME ERROR 516 = no fix yet: antenna outdoors / near a window, wait a few minutes)")
    cfg = {"type": "nmea", "port": stable_name(nmea_port), "baud": 115200, "at_port": stable_name(atp),
           "at_init": ["AT+QGPS=1"]}
    print("\nsetting for dms/device.json:\n  \"gnss\": " + json.dumps(cfg))
    dev = os.path.join(HERE, "device.json")
    if "--apply" in sys.argv:
        if os.path.exists(dev):
            d = json.load(open(dev))
            d["gnss"] = cfg
            json.dump(d, open(dev, "w"), indent=1)
            print("written to", dev, "- restart the DMS to use it")
        else:
            print("no", dev, "yet - copy the vehicle's device.json first, then run: dms modem --apply")
    if cfg["port"].startswith("/dev/ttyUSB"):
        print("note: port numbers can change if other USB serial devices are plugged in;"
              " install pi/99-quectel-ec200.rules for fixed names")
    return 0


if __name__ == "__main__":
    sys.exit(main())
