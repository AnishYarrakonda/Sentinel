# SENTINEL

A scout drone flies upwind, hits a gust first, and radios a warning so a follower drone can brace before the gust arrives. We are measuring how much that warning helps.

This is a high school science fair project (ACSEF 2027). It uses two Crazyflie 2.1+ drones and an indoor fan wall with servo-driven flaps that make gusts. There are no results here yet.

## Safety first

- **Never run anything here that can spin a motor, fan or servo unless someone is in the room and everyone is clear.** Our adult supervisor has to be there for every flight.
- Indoors only.
- `fly_both.py` waits for a person to type `go`. While the drones fly, ENTER cuts both motors.
- **Don't run the full fan wall yet.** The team has it on hold until the fan power supply and fuse question is settled.
- Turn fan power on only after the Arduino is running. The fans jump to full speed whenever it restarts.
- No data or calibration flights until the team's Phase 0 rule page is approved.

## What's in here

| Path | What it is |
|---|---|
| `drones/fly_both.py` | Practice program. Checks both drones, then both hover and land together. |
| `shared/` | Settings, coordinates, clocks, the warning message and the log files. Every number lives in `shared/settings.toml`. |
| `sim/` | Runs a complete pretend gust to test our code. Its numbers are made up and are never a result. |
| `firmware/rig_controller/` | Arduino Mega program for the fan wall and flaps, with its own README. |
| `tests/` | Tests that use pretend drones. No radio needed. |
| `docs/ai-code-log.md` | Which code AI wrote, when, and from what prompt. |
| `docs/rig-firmware-spec.md` | What the rig program was asked to do (Nov 2026). |

New code goes in the folder it fits: `shared/` for what several programs need, `drones/` for practice programs that talk to a drone, `firmware/` for boards, `docs/` for notes about the code. Raw flight logs go in the team's Drive folder, not here.

## What has been tested

| Program | Simulation | Bench | Flight |
|---|---|---|---|
| `fly_both.py` (this version, 28 Dec) | Yes, 13 tests with pretend drones | Not recorded | **Not flown yet** |
| `rig_controller.ino` | Version 1.1: gust commands only | Compiled, uploaded, and answered `h` and `s` on 24 Nov. Changed the speed of fan columns C1 and C2 on 25 Nov. Servo and flaps: no record of a test. **All of that was version 1.** Version 1.1 (28 Dec) compiles and passed a pretend-board check, but isn't on the Arduino yet. | Not used with a flight yet |
| `shared/` and `sim/` | Yes, 54 tests, and whole pretend gusts | No | No |

An earlier version of `fly_both.py` made our first two-drone flight on 27 Dec. Both drones hovered. The program cut the motors about 1 second into landing because Drone 2 drifted too far.

**After a motor cut:** the program now stops. Check both drones, then run it again. It used to restart the drones by itself, which can twitch the props while someone is reaching for one.

**Battery limit:** `fly_both.py` won't take off if either drone is below 4.1 V. That's our working limit until we do a battery test, not a measured one.

## Run the tests (safe, nothing moves)

You need [uv](https://docs.astral.sh/uv/). From the main folder:

```bash
uv run --python 3.12 --with cflib python -m unittest discover -s tests -v
```

GitHub runs the same tests on every pull request.

## Run one pretend gust (safe, nothing moves)

```bash
uv run --python 3.12 python -m sim.run_gust --test T5 --gust G-fast
```

It writes a full log in `sim_runs/`. The numbers are made up, so they only test the code.

## Fly both drones (practice only)

Mac or Linux, with one Crazyradio plugged in and both drones on:

```bash
uv run --with cflib python drones/fly_both.py          # full check: 10 restarts, then asks before flying
uv run --with cflib python drones/fly_both.py quick    # short check: 1 restart, then asks before flying
```

Both commands restart the drones, so the props may twitch before anyone types `go`. The drones' radio addresses are at the top of the file. It saves `fly_both_log.txt` and `fly_both_flights.csv` next to itself.

## How we work

1. One branch per task, named like `yourname/fan-control`. Never push to `main`.
2. Open a pull request. Say what changed and how it was tested: simulation, bench or flight.
3. A teammate looks at it before it's merged.
4. If AI wrote any of it, add it to `docs/ai-code-log.md`.
5. This repo is public. Never commit passwords, keys, emails, addresses, phone numbers or signed forms.
