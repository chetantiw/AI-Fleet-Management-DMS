"""Copy main.py to the alcohol box (ESP32 running MicroPython) over its raw REPL.

Used by flash.sh instead of `mpremote fs cp`. On the CH340 DevKit fitted to VEH-102, mpremote timed
out ("timeout waiting for first EOF reception"), and the board restarted during its first flash write.
This uploader:
  - opens the port with RTS/DTR released, so the auto-reset circuit does not restart the board
  - sends code slowly, in small pieces, and writes main.py 64 bytes at a time
  - drops the CPU to 80 MHz while writing flash, so the current spike stays below brownout
  - checks the size on the board, then soft-resets so main.py runs, and prints its first output
If the board restarts mid-way it prints the restart lines (rst:..., Brownout) to show why.

usage: python upload_main.py PORT main.py      (with the DMS stopped: it holds /dev/alcohol)
"""
import sys
import time

import serial

port, src = sys.argv[1], sys.argv[2]
data = open(src, "rb").read()
s = serial.Serial()
s.port, s.baudrate, s.timeout = port, 115200, 0.2
s.rts = False
s.dtr = False                                    # set before open: no reset pulse
s.open()


def read_for(sec):
    end, buf = time.time() + sec, b""
    while time.time() < end:
        buf += s.read(512)
    return buf


def read_until(marker, sec):
    end, buf = time.time() + sec, b""
    while time.time() < end:
        buf += s.read(256)
        if marker in buf:
            return buf
    text = buf.decode(errors="replace")
    reason = [l for l in text.splitlines() if l.startswith("rst:") or "BOD" in l or "Brownout" in l]
    raise TimeoutError(f"no {marker!r} within {sec}s. Board restart lines: {reason or 'none'}\n{text[-900:]}")


def send_slow(b):
    for i in range(0, len(b), 32):
        s.write(b[i:i + 32])
        s.flush()
        time.sleep(0.01)


def raw_exec(code, sec=10):
    send_slow(code.encode() + b"\x04")
    out = read_until(b"\x04>", sec)              # "OK" + stdout + \x04 + stderr + \x04 + ">"
    body = out.split(b"OK", 1)[-1]
    stdout, _, rest = body.partition(b"\x04")
    stderr = rest.split(b"\x04")[0]
    if stderr.strip():
        raise RuntimeError(stderr.decode(errors="replace"))
    return stdout.decode(errors="replace")


print("1. board output after opening the port:")
print("  ", read_for(2)[-300:])
s.write(b"\r\x03\x03")                           # stop a running main.py
time.sleep(0.3)
print("2. after Ctrl-C:", read_for(1)[-120:])
s.write(b"\x01")                                 # raw REPL
print("3.", read_until(b"raw REPL; CTRL-B to exit\r\n>", 5)[-60:])
print("4. MicroPython:", raw_exec("import sys; print(sys.implementation)").strip())
print("   last reset cause:", raw_exec("import machine; print(machine.reset_cause())").strip(),
      "(1=power on, 2=hard, 3=watchdog, 4=deep sleep, 5=soft)")
raw_exec("machine.freq(80000000)")               # less current while writing flash
raw_exec("f = open('main.py', 'wb')")
for i in range(0, len(data), 64):
    raw_exec(f"f.write({data[i:i + 64]!r})")
    if i % 1024 == 0:
        print(f"   {i}/{len(data)} bytes", flush=True)
raw_exec("f.close()")
size = raw_exec("import os; print(os.stat('main.py')[6])").strip()
print(f"5. main.py written on the board: {size} bytes (local file {len(data)} bytes)")
if int(size) != len(data):
    sys.exit("FAIL: size mismatch")
s.write(b"\x02")                                 # back to the normal REPL
time.sleep(0.3)
read_for(0.5)
s.write(b"\x04")                                 # soft reset -> runs main.py
print("6. board output with main.py running:")
print(read_for(4).decode(errors="replace")[-600:])
print("DONE")
