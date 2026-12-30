# fan_pico: each fan at its own speed

**What this is:** the program for our 3 Raspberry Pi Picos. Each Pico runs some of the 35 fans, so rows or patterns can be on while others are off. It only acts when the computer sends a command over USB.

**How it has been tested:** in simulation, and by running this exact file with MicroPython on a computer with pretend pins. On 29 Dec 2026 it also ran on one real Pico (MicroPython 1.29.0, USB, set as board 1), and the replies to `s`, `f`, `x` and one second of quiet matched the table below.

**Speed control of a real fan has not worked yet.** In the first one-fan tests that evening, the fan either got no power or ran at full speed whatever it was told. It also stayed at full speed when its speed wire was joined to ground, with no Pico involved, so the cause may be the plug, the wire or the fan. It isn't found yet. Not tested either: the program starting by itself after a replug. The wiring below is still a proposal.

`main.py` is the whole program. It is written in MicroPython, which is Python for small boards.

## Put it on a Pico (fan power OFF)

1. Install MicroPython on the Pico and open it with the Thonny editor. The steps are on the [MicroPython page for the Pico](https://micropython.org/download/RPI_PICO/).
2. Save `main.py` onto the Pico.
3. Save a file called `board_number.txt` onto the Pico. It holds one digit: `1`, `2` or `3`. Write the same number on the Pico with a marker.
4. Unplug it and plug it in again. The program starts by itself.

Without `board_number.txt` the Pico refuses to turn on any fan.

## Commands

| The computer sends | The Pico answers | What happens |
|---|---|---|
| `f R1C1 40` | `OK,FAN,R1C1,40` | That fan goes to 40 percent |
| `s` | `STATUS,1,12` | Board number, and how many fans are on |
| `k` | nothing | "Keep going, I'm still here" |
| `x` | `OK,STOP` | All its fans to 0 |
| nothing for 1 second | `FAULT,QUIET` | All its fans to 0, by itself |

Something it doesn't understand gets `ERR,...` and changes nothing. If the program freezes, the Pico restarts itself after 2 seconds.

## Wiring (proposed)

One Pico per power hub, so a broken Pico only touches that hub's fans. Fan R3C2 is row 3 from the top, column 2 from the left, **seen from the front**.

| Pico pin | Pico 1 (C1, C2) | Pico 2 (C3, C4, C5) | Pico 3 (C6, C7) |
|---|---|---|---|
| GP0 | R1C1 | R1C3 | R1C6 |
| GP1 | R2C1 | R2C3 | R2C6 |
| GP2 | R3C1 | R3C3 | R3C6 |
| GP3 | R4C1 | R4C3 | R4C6 |
| GP4 | R5C1 | R5C3 | R5C6 |
| GP5 | R1C2 | R1C4 | R1C7 |
| GP6 | R2C2 | R2C4 | R2C7 |
| GP7 | R3C2 | R3C4 | R3C7 |
| GP8 | R4C2 | R4C4 | R4C7 |
| GP9 | R5C2 | R5C4 | R5C7 |
| GP10 | | R1C5 | |
| GP11 | | R2C5 | |
| GP12 | | R3C5 | |
| GP13 | | R4C5 | |
| GP14 | | R5C5 | |

**Why GP0 to GP14?** A Pico makes 16 separate speed signals, and pins 16 apart share one (GP0 and GP16, for example). These 15 are all different.

The path of one speed signal: **Pico pin, then level shifter low side, then level shifter high side, then fan pin 4.**

| Connect | To |
|---|---|
| Level shifter low-side power (LV) | Pico 3V3 |
| Level shifter high-side power (HV) | 5 V from the power supply. **Never 12 V** |
| Level shifter GND | Pico GND **and** power supply GND |
| Fan pin 4 (speed) | Level shifter high side |

Two things to undo first:

- **The speed wire of each column is shared right now.** Our fans are chained, so one signal reaches all 5. Each fan's pin 4 has to be cut off from the chain, or the 5 signals fight each other.
- **Take Arduino pin 11 off the hubs.** Otherwise it fights the Picos.

## Level shifters: what to check

Ours is a Coliao 12-pack of small boards with 4 channels and 4 tiny transistors, so the first row of this table. The mark on the transistors hasn't been read. The type matters:

| Type | Turns the signal around? | Pico starting up or unplugged |
|---|---|---|
| Small board with 4 channels and 4 tiny transistors (often marked BSS138) | No | **The fan probably goes to FULL speed**, because the board pulls the wire up to 5 V |
| Chip such as 74HCT245 or 74AHCT125 running on 5 V, plus a 10 kΩ resistor from each input to GND | No | The fan should stop, because the resistor holds the signal at 0 |
| A single transistor per fan | **Yes.** Set `INVERTED = True` in `main.py` | The fan goes to full speed |

This table is worked out from how the parts are built. One part was measured on 29 Dec 2026: one channel of one of our boards, with a multimeter, 5 V from USB and no fan. The fan side read 0.19 V in one test and 5.19 V in the other. We read that as 0.19 V with the program running and 5.19 V with no program on the Pico, which matches the first row. A fully unplugged Pico wasn't tested. The bench checklist has the full test. Sources: [how the transistor type works (NXP)](https://www.mouser.com/pdfDocs/AN10441.pdf), and [a fan with no speed signal runs at full speed (Noctua)](https://noctua.at/en/support/faqs/microcontroller-guide-pwm-setup-and-rpm-monitoring).

So, until the unplugged case is measured with a fan: **a dead Pico can mean full speed. The fan power switch is the real emergency stop.** Turn the boards on first and the fan power last. When you finish, fan power off first.

**Does 0 percent stop a fan?** The maker says [0 rpm below 5 percent](https://www.arctic.de/us/P14-Pro-PST/ACFAN00314A). Nobody has checked ours yet: `python -m rig.bench one-fan R1C1`.
