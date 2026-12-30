# rig_controller: beginner guide

**What this is:** the Arduino Mega 2560 program that runs the gust rig. It sets one shared speed for all fans, opens and closes the flaps with one servo, reads fan speed from the 3 hubs, and watches the "flaps fully open" microswitch. It only acts when it gets a command over the USB cable. It never talks to the drones.

> **Update, 28 Dec 2026.** The rest of this page is from November, before the plan changed.
> - The review committee approved the plan and Addendum 1 on 26 Dec. Data and calibration flights still wait for the Phase 0 rule page.
> - On the FainWan hub, the speed signal goes into an empty **fan** header (FAN-4: pin 1 to GND, pin 4 to Arduino pin 11), because its own PWM input header has no ground. This worked for columns C1 and C2 on 25 Nov.
> - This program still sets **one speed for all fans**. Separate control of each fan is the job of 3 Raspberry Pi Picos. Their program is in [`fan_pico`](../fan_pico/README.md), tried on one real Pico, but it hasn't controlled a real fan's speed yet.
> - Bench checks 1 and 2 passed on 24 Nov. Check 3 was partly done on 25 Nov (C1 and C2 changed speed). We have no record of checks 4 to 6, the servo and flap ones.
> - Since version 1.1 it refuses a gust (`ERR,SWITCH_STUCK`) if the "fully open" switch is already pressed. The Arduino still has version 1 until someone uploads the newest one.
> - **New in version 1.2:** it reports the flap switch the moment the flaps are open, also during a gust. `t` answers with its clock. And with the fans on or the flaps open, it **stops everything after 1 second without a command** (`FAULT,QUIET`). So in the Serial Monitor `f 30` runs for only 1 second. Use `python -m rig.bench console`, which keeps telling it that someone is there. The newer steps are in [the bench checklist](../../rig/BENCH-CHECKLIST.md).
> - **New in version 1.3:** `w 1` sends the wind sensor's raw numbers 100 times a second (`WIND,time,OUT,TMP`). `-1` means nothing is connected. Untested with a real sensor. The wiring is in [the rig README](../../rig/README.md#the-wind-sensor).
> - A gust shorter than 500 ms ends before the switch check times out, so a stuck flap gives **no** `FAULT`. It only shows as `-1` in the `GUST` line. Treat any gust with `-1` as failed.
> - The full fan wall is on hold until the power supply and fuse question is settled, so skip `f 100` with all fans connected.

**Project rule:** until the SRC approves the project, only do the **bench function checks** below. Do not take measurements, do not record data, and do not fly. This firmware does not log anything. Logging will be done later by the ground computer.

## Wiring

| Signal | Mega pin | Connect to | Notes |
|---|---|---|---|
| Fan PWM (speed) | 11 | PWM pin of all 3 fan hubs | 25 kHz, one shared speed |
| Servo signal | 8 | Servo signal wire (usually orange or yellow) | Servo **power** comes from the 6 V buck converter, not from the Arduino |
| Tach hub 1 | 2 | Hub 1 tach (RPM) pin | |
| Tach hub 2 | 3 | Hub 2 tach pin | |
| Tach hub 3 | 18 | Hub 3 tach pin | |
| Microswitch | 22 | Switch **NO** terminal | Switch **COM** goes to GND |
| GND | any GND | Servo GND **and** PC power supply GND | All grounds must be tied together |
| Wind sensor OUT | A0 | Sensor OUT | 0 to 3.3 V. The sensor has its own 12 V adapter. Never 12 V on this pin |
| Wind sensor TMP | A1 | Sensor TMP | Same |
| LED | 13 (built in) | nothing | On = flaps commanded open |

Fans get 12 V from the PC power supply through the hubs. Never power the fans or the servo from the Arduino's 5 V pin.

## Uploading (Arduino IDE 2)

1. Plug the Mega into the computer with USB.
2. Open `rig_controller.ino` in Arduino IDE 2. The folder must be named `rig_controller`, the same as the file.
3. **Tools > Board**: choose *Arduino Mega or Mega 2560*. **Tools > Port**: choose the port that shows the Mega.
4. Click **Upload** (the right arrow). No extra libraries are needed. `Servo` comes with the IDE.
5. Open **Tools > Serial Monitor**. Set **115200 baud** and **Newline**.

Opening the Serial Monitor restarts the board. That is normal. Each restart closes the flaps and turns the fans off.

**Before the belts go on:** with only the servo connected, use `o` and `c` to find the real closed and open angles. Then change `SERVO_CLOSED_DEG` / `SERVO_OPEN_DEG` in the block at the top of the .ino marked *CHANGE THESE AFTER BENCH CALIBRATION*, and upload again.

## Commands

| Type | What happens |
|---|---|
| `h` | help |
| `f 30` | all fans to 30 % (0–100) |
| `o` / `c` | open and hold / close the flaps |
| `g 300` | one gust: open, then close 300 ms later (50–2000) |
| `s` | status: `STATUS,fan%,rpm1,rpm2,rpm3,settled,OPEN/CLOSED,switch` |
| `t` | the time on its own clock, in microseconds: `OK,TIME,...` |
| `k` | "keep going, I'm still here". No answer |
| `w 1` / `w 0` | wind sensor readings on / off |
| `x` | **STOP**: flaps closed, fans 0 % |

## Bench checks (function checks only, allowed before SRC)

1. Upload, open the Serial Monitor at 115200, and see `INFO,SENTINEL rig_controller v1.3 ready`.
2. `h` prints the help lines (`INFO,...`). `s` prints one `STATUS,...` line.
3. `f 30` makes the fans spin slower than full, `f 100` runs them at full speed, and `f 0` slows them down or stops them.
4. With the servo connected (**no belts**), `o` and `c` swing the servo between the two angles.
5. `g 300` opens the flaps and closes them about 0.3 s later. During a long `g 2000`, typing `x` closes them immediately.
6. Type `o` and press the microswitch by hand within 0.5 s: `EVT,SWITCH,...` appears. Type `o` and don't press it: after 0.5 s you get `FAULT,SWITCH_TIMEOUT`, and the rig goes to its safe state (flaps closed, fans off).

**Never put a hand near the flaps while the servo has power.** They close by themselves after 1 quiet second, and half a second after opening if the switch isn't pressed. For any work by hand, turn the servo power off first. Steps 4 and 6 are done with no belts on.

If anything acts strangely, type `x` or unplug the power supply.
