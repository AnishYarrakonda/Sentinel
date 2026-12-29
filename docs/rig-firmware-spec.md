# Rig firmware spec — `firmware/rig_controller/rig_controller.ino`

Written by the planner, 24 Nov 2026. Source of truth: SENTINEL spec final §6.2, §6.3, §7.1, §7.3.

## What the rig is
- 35 Arctic P14 Pro PST fans (140 mm, 4-pin PWM, 12 V) in 7 columns × 5, blowing into a box.
- The box's front has 9 coroplast flaps (slats). Closed = no air out. Open = gust.
- All 9 flaps are linked by GT2 belts to ONE servo (ANNIMOS 35 kg, 180°), servo pulley 2:1 to flap pulleys, so ~45° of servo ≈ 90° of flap.
- A microswitch on a small arm on flap 9 closes when the flaps reach FULLY OPEN (hard stop).
- Fans are powered from a PC power supply through PWM fan hubs. Each hub forwards ONE speed (PWM) signal to all its fans and reports ONE tach signal (from its port-1 fan). There will be 3 hubs → 3 tach signals.
- Servo is powered from a separate 6 V buck converter. Arduino GND, servo GND and power-supply GND are tied together.

## Pins (Arduino Mega 2560)
| Signal | Pin | Notes |
|---|---|---|
| Fan PWM (to all 3 hubs) | 11 | Timer1 / OC1A, **25 kHz** (Intel 4-pin fan spec). Configure Timer1 directly; do not use analogWrite on 11. |
| Servo signal | 8 | Built-in Servo library |
| Tach hub 1 / 2 / 3 | 2, 3, 18 | External interrupts, INPUT_PULLUP (tach is open-collector), 2 pulses per revolution |
| Microswitch | 22 | INPUT_PULLUP, switch COM→GND, NO→pin. LOW = flaps fully open |
| Built-in LED | 13 | Mirrors flap state (on = open) |

Note: Servo library on the Mega takes Timer5 first, so it doesn't fight Timer1. Keep it that way (one servo only).

## Calibration constants (top of file, clearly marked "CHANGE THESE AFTER BENCH CALIBRATION")
- `SERVO_CLOSED_DEG = 40`, `SERVO_OPEN_DEG = 75` (placeholders — real values found on the bench).
- `SWITCH_TIMEOUT_MS = 500` — if the switch hasn't closed this long after an open command, report a fault.
- `GUST_MIN_MS = 50`, `GUST_MAX_MS = 2000` — reject gust durations outside this.
- `FAN_PCT_MAX = 100`.
- `TACH_STABLE_WINDOW_MS`, `TACH_STABLE_TOLERANCE_PCT` (e.g. 2000 ms, 3%) for the "fans settled" flag.

## Serial protocol
115200 baud, newline-terminated, case-insensitive, one command per line. Every reply line starts with a tag so a computer can parse it and a human can read it.

| Command | Does | Reply |
|---|---|---|
| `h` | help | `INFO,...` lines listing commands |
| `f <0-100>` | set shared fan speed % | `OK,FAN,<pct>` |
| `o` | open flaps and hold | `OK,OPEN,<t_cmd_us>` then `EVT,SWITCH,<t_switch_us>` or `FAULT,SWITCH_TIMEOUT` |
| `c` | close flaps | `OK,CLOSE,<t_cmd_us>` |
| `g <ms>` | one gust: open, hold `<ms>` measured from the open command, close | `OK,GUST,<id>,<ms>` then one summary line `GUST,<id>,<ms>,<t_open_cmd_us>,<t_switch_us or -1>,<t_close_cmd_us>` |
| `s` | status | `STATUS,<fan_pct>,<rpm1>,<rpm2>,<rpm3>,<settled 0/1>,<flap OPEN/CLOSED>,<switch 0/1>` |
| `x` | **stop everything**: flaps closed, fans 0 % | `OK,STOP` |
| anything else | — | `ERR,<reason>` |

Rules:
- A gust must be **non-blocking**: the loop keeps reading serial (so `x` works mid-gust) and keeps counting tach. Use `millis()/micros()` state machines, no `delay()` in the main logic.
- Reject `g` while a gust is already running (`ERR,BUSY`) and reject out-of-range values (`ERR,RANGE`).
- Gust ids count up from 1 since boot.
- Timestamps are Arduino `micros()`. The host computer does all real logging and scheduling (random 8–14 s spacing, shuffled seed) — **not this firmware**.
- RPM computed from tach pulse counts over a rolling ~1 s window. "Settled" = all 3 RPMs within tolerance of their own average for the whole stable window (and fan pct > 0).
- Boot: flaps CLOSED, fans 0 %, print `INFO,SENTINEL rig_controller v1 ready`.
- Never print continuously by itself except event lines (`EVT`, `GUST`, `FAULT`) — status only on `s`.

## Out of scope for v1
- Host-side Python scheduler/logger (separate spec later).
- Anything touching the drones or radio.

## Bench checks (function checks only — allowed before SRC)
1. Upload, open Serial Monitor at 115200, see the ready line.
2. `h` prints help. `s` prints a status line.
3. `f 30` → fans spin slower than full; `f 100` → full; `f 0` → slow/stop.
4. With servo connected (no belts): `o` / `c` swing the servo between the two angles.
5. `g 300` opens then closes ~0.3 s later; hold the microswitch down by hand during a long `g 2000`, then `x` closes immediately (without the switch held, the rig faults by itself after 0.5 s — that's correct).
6. Press the microswitch by hand during `o` → `EVT,SWITCH` appears; don't press → `FAULT,SWITCH_TIMEOUT`.
