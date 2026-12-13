"""
Breath alcohol test with the USB alcohol box (ESP32 + MQ-3, firmware in pi/esp32-alcohol/main.py).

The box sends ~10 JSON lines a second: {"dev":"alcohol","mv":812,"btn":0,...}; mv is the MQ-3
output at the ESP32 pin. This module reads it in the background (re-opening the port after
unplugging, like gnss.py) and runs the test:

  1. warm-up    the MQ-3 heater needs about 2 min after power-on; tests wait until the reading is steady
  2. start      when a driver is confirmed by face (DRIVER_VERIFIED / UNKNOWN_DRIVER / DRIVER_CHANGED),
                or when the box's button is pressed
  3. blow       the box LED blinks; the driver holds the button and blows for `blow_s`
  4. result     rise = peak - clean-air baseline
                  ALCOHOL_TEST_INVALID  button held < min_hold_s, or the tested face was not in the seat
                  ALCOHOL_FAIL          rise >= fail_rise_mv  (red LED, 3 beeps)
                  ALCOHOL_PASS          otherwise              (green LED)
     After a FAIL or INVALID result the button starts a retest at once; a new driver is tested again.

MQ-3 readings are relative, not a calibrated BAC: set fail_rise_mv from tests with a known source.
A reading near 0 V for 5 s means no sensor is connected (state "no sensor"; no tests are run).
"""
import collections
import json
import statistics
import threading
import time

try:
    import serial
except ImportError:            # tests without pyserial
    serial = None

CFG = dict(
    port="/dev/alcohol",
    warmup_s=120.0,        # MQ-3 heater warm-up after the box powers on
    steady_mv=40,          # ...and the reading must vary less than this over steady_s
    steady_s=20.0,
    baseline_s=60.0,       # clean-air baseline = median of the last 60 s while idle
    no_sensor_mv=200,      # below this for 5 s = no MQ-3 on the pin (the ESP32 reads ~140 mV at 0 V)
    blow_s=8.0,            # length of the blow window
    min_hold_s=3.0,        # the button must be held this long during the window
    face_frac=0.6,         # the tested driver must be seen in >= 60% of frames during the window
    fail_rise_mv=400,      # rise above baseline that counts as alcohol (calibrate!)
    test_on_driver=True,   # start a test automatically when a driver is confirmed
)


class AlcoholBox:
    RETRY_MAX_S = 30

    def __init__(self, cfg=None, log=print, start=True):
        self.c = dict(CFG, **(cfg or {}))
        self.log = log
        self.ser, self.lock = None, threading.Lock()
        self.q = collections.deque()            # (t_monotonic, mv)
        self.btn = 0
        self.connected_at = None
        self.state, self.result = "disconnected", None
        self.test = None
        self.tested_driver = None
        self.last_rise = None
        if start:
            threading.Thread(target=self._run, daemon=True).start()

    # ------------------------------------------------------------------ serial side
    def send(self, cmd):
        s = self.ser
        if s is not None:
            try:
                s.write((cmd + "\n").encode())
            except Exception:
                pass

    def _run(self):
        wait, said = 2, False
        while True:
            if self.ser is None:
                try:
                    s = serial.Serial(self.c["port"], 115200, timeout=1)
                    s.dtr = False      # keep the ESP32 running: DTR/RTS low = no reset into the bootloader
                    s.rts = False
                    self.ser, wait, said = s, 2, False
                    self.connected_at = time.monotonic()
                    self.log(f"alcohol box: reading {self.c['port']}")
                except Exception as e:
                    if not said:
                        self.log(f"alcohol box: cannot open {self.c['port']} ({e}); retrying")
                        said = True
                    time.sleep(wait)
                    wait = min(wait * 2, self.RETRY_MAX_S)
                    continue
            try:
                line = self.ser.readline()
            except Exception as e:
                self.log(f"alcohol box: lost {self.c['port']} ({e})")
                self._close()
                continue
            self.feed(line, time.monotonic())

    def _close(self):
        try:
            self.ser.close()
        except Exception:
            pass
        self.ser, self.connected_at = None, None
        with self.lock:
            self.q.clear()

    def feed(self, line, t):
        """One line from the box (bytes or str)."""
        try:
            d = json.loads(line)
        except Exception:
            return
        if not isinstance(d, dict) or "mv" not in d:
            return
        with self.lock:
            self.q.append((t, int(d["mv"])))
            while t - self.q[0][0] > max(self.c["baseline_s"], self.c["steady_s"]) + 15:
                self.q.popleft()
            self.btn = int(d.get("btn", 0))

    # ------------------------------------------------------------------ readings
    def _window(self, t, span, until=None):
        with self.lock:
            return [v for tt, v in self.q if t - span <= tt <= (until if until is not None else t)]

    def latest(self):
        with self.lock:
            return self.q[-1][1] if self.q else None

    def baseline(self, t):
        v = self._window(t, self.c["baseline_s"])
        return statistics.median(v) if len(v) >= 20 else None

    def _sensor_state(self, t):
        if self.connected_at is None and not self.q:
            return "disconnected"
        recent = self._window(t, 5.0)
        if not recent:
            return "disconnected"
        if max(recent) < self.c["no_sensor_mv"]:
            return "no sensor"
        since = t - (self.connected_at if self.connected_at is not None else t)
        steady = self._window(t, self.c["steady_s"])
        if since < self.c["warmup_s"] or len(steady) < 20 or max(steady) - min(steady) > self.c["steady_mv"]:
            return "warming"
        return "ready"

    # ------------------------------------------------------------------ test logic (called every frame)
    def update(self, t, face, driver, id_events):
        """t: monotonic seconds; face: driver face seen this frame; driver: confirmed name or None;
        id_events: identity events of this frame [(name, label, sim)]. Returns [(event, details)]."""
        c, out = self.c, []
        pressed = bool(self.btn and not getattr(self, "_btn_was", 0))   # a new press, not a held button
        self._btn_was = self.btn
        if self.test is not None:
            tst = self.test
            tst["frames"] += 1
            tst["face_ok"] += bool(face and driver == tst["driver"])
            if self.btn:
                tst["held"] += min(t - tst["last"], 0.5)
            tst["last"] = t
            if t - tst["t0"] >= c["blow_s"]:
                out.append(self._finish(t))
            return out
        st = self._sensor_state(t)
        self.state = st
        if st != "ready":
            return out
        new_driver = any(e in ("DRIVER_VERIFIED", "UNKNOWN_DRIVER", "DRIVER_CHANGED") for e, _, _ in id_events)
        if (c["test_on_driver"] and new_driver and driver and driver != self.tested_driver) or \
                (pressed and driver):
            self._start(t, driver)
        return out

    def _start(self, t, driver):
        base = self.baseline(t)
        self.test = dict(t0=t, last=t, driver=driver, base=base, frames=0, face_ok=0, held=0.0)
        self.state, self.result = "blow", None
        self.send("OFF")
        self.send("LED BLINK")
        self.send("BEEP 1")
        self.log(f"alcohol test started for {driver} (baseline {base} mV): hold the button and blow")

    def _finish(self, t):
        c, tst = self.c, self.test
        self.test = None
        self.send("LED OFF")
        vals = self._window(t, c["blow_s"] + 0.5)
        peak = max(vals) if vals else None
        base = tst["base"]
        rise = (peak - base) if (peak is not None and base is not None) else None
        face_frac = tst["face_ok"] / max(tst["frames"], 1)
        why = ""
        if tst["held"] < c["min_hold_s"]:
            ev, why = "ALCOHOL_TEST_INVALID", f"button held {tst['held']:.1f} s of {c['min_hold_s']:.0f} s"
        elif face_frac < c["face_frac"]:
            ev, why = "ALCOHOL_TEST_INVALID", f"{tst['driver']} seen in {face_frac:.0%} of the test"
        elif rise is None:
            ev, why = "ALCOHOL_TEST_INVALID", "no sensor reading"
        elif rise >= c["fail_rise_mv"]:
            ev = "ALCOHOL_FAIL"
        else:
            ev = "ALCOHOL_PASS"
        self.last_rise = rise
        self.result = ev
        self.state = {"ALCOHOL_PASS": "pass", "ALCOHOL_FAIL": "fail"}.get(ev, "invalid")
        if ev == "ALCOHOL_PASS":
            self.tested_driver = tst["driver"]
            self.send("GREEN")
        elif ev == "ALCOHOL_FAIL":
            self.tested_driver = None          # the button (or the next driver check) starts a retest
            self.send("RED")
            self.send("BEEP 3")
        else:
            self.tested_driver = None
            self.send("BEEP 2")
        details = f"rise {rise} mV (peak {peak}, baseline {base})" + (f"; {why}" if why else "")
        self.log(f"{ev} {tst['driver']}: {details}")
        return ev, details

    def status(self, t):
        """Keys for telemetry and the live view."""
        st = "blow" if self.test is not None else self.state
        return dict(alcohol=st if self.result is None or self.test is not None else
                    {"ALCOHOL_PASS": "pass", "ALCOHOL_FAIL": "fail"}.get(self.result, "invalid"),
                    alcohol_sensor=self._sensor_state(t), alcohol_mv=self.latest(),
                    alcohol_rise_mv=self.last_rise)
