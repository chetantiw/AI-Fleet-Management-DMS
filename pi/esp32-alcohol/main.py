# Fleet DMS alcohol sensor box: ESP32 + MQ-3, connected to the Raspberry Pi over USB.
# Runs as main.py under MicroPython. Sends one JSON line about 10 times a second:
#   {"dev":"alcohol","mv":812,"raw":1003,"btn":0,"ms":123456}
# mv = MQ-3 output at the ESP32 pin in millivolts (after the 10k/20k divider), btn = 1 while the
# test button is held. The Pi decides pass / fail; this board only measures and shows signals.
# Commands from the Pi, one per line: PING, LED ON|OFF|BLINK, GREEN, RED, OFF, BEEP <n>
#
# Wiring (classic ESP32 DevKit):
#   MQ-3 VCC -> 5V/VIN, GND -> GND, AOUT -> 10k -> GPIO34, GPIO34 -> 20k -> GND
#   Test button: the board's BOOT button (GPIO0) works; an external button GPIO0 -> GND too
#   Optional: green LED GPIO26, red LED GPIO27 (each with ~330 ohm), buzzer GPIO25 (active type)
import sys, time, json, select
from machine import ADC, Pin

FW = "alcohol-1.0"
adc = ADC(Pin(34))
adc.atten(ADC.ATTN_11DB)                 # full range about 0..3.1 V
btn = Pin(0, Pin.IN, Pin.PULL_UP)
led = Pin(2, Pin.OUT)                    # on-board blue LED on most DevKits
green, red, buzz = Pin(26, Pin.OUT), Pin(27, Pin.OUT), Pin(25, Pin.OUT)
for p in (led, green, red, buzz):
    p.value(0)

poll = select.poll()
poll.register(sys.stdin, select.POLLIN)
line, blink, beeps, beep_t = "", False, 0, 0


def send(d):
    sys.stdout.write(json.dumps(d) + "\n")


def command(c):
    global blink, beeps
    c = c.strip().upper()
    if c == "PING":
        send({"dev": "alcohol", "fw": FW, "pong": 1})
    elif c == "LED ON":
        blink = False; led.value(1)
    elif c == "LED OFF":
        blink = False; led.value(0)
    elif c == "LED BLINK":
        blink = True
    elif c == "GREEN":
        green.value(1); red.value(0)
    elif c == "RED":
        green.value(0); red.value(1)
    elif c == "OFF":
        green.value(0); red.value(0)
    elif c.startswith("BEEP"):
        parts = c.split()
        beeps = min(int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1, 10) * 2


send({"dev": "alcohol", "fw": FW, "hello": 1})
next_t = time.ticks_ms()
while True:
    while poll.poll(0):                  # read any command characters without blocking
        ch = sys.stdin.read(1)
        if ch in "\r\n":
            if line:
                command(line)
            line = ""
        elif len(line) < 40:
            line += ch
    now = time.ticks_ms()
    if beeps and time.ticks_diff(now, beep_t) >= 0:
        buzz.value(beeps % 2 == 0)       # on, off, on, off ...
        beeps -= 1
        beep_t = time.ticks_add(now, 120)
        if not beeps:
            buzz.value(0)
    if time.ticks_diff(now, next_t) >= 0:
        next_t = time.ticks_add(next_t, 100)
        uv = sum(adc.read_uv() for _ in range(16)) // 16      # calibrated, averaged
        raw = sum(adc.read() for _ in range(4)) // 4
        if blink:
            led.value((now // 250) % 2)
        send({"dev": "alcohol", "mv": uv // 1000, "raw": raw, "btn": 1 - btn.value(), "ms": now})
    time.sleep_ms(5)
