# SENTINEL

A scout drone flies upwind, hits a gust first, and radios a warning so a follower drone can brace before the gust arrives. We are measuring how much that warning helps.

This is a high school science fair project (ACSEF 2027). It uses two Crazyflie 2.1+ drones and an indoor fan wall with servo-driven flaps that make gusts. There are no results here yet.

## Safety first

- **Never run anything here that can spin a motor, fan or servo unless someone is in the room and everyone is clear.** Our adult supervisor has to be there for every flight.
- Indoors only.
- `fly_both.py` waits for a person to type `go`. If something goes wrong, it lands both drones gently. In the air, ENTER or Ctrl+C once lands both gently. Either one a second time, however long after, cuts the motors and both drones drop. They count together, so one of each also cuts. Don't hold them down: the keys repeat, so it can count as two. `battery_test.py` and `landing_test.py` work the same way. All three refuse to fly if our landing app doesn't answer, and land if it stops answering in the air for about a second. **With the radio gone nobody can stop a drone that is landing by itself, so stay clear.**
- `flight/fly_path.py` also waits for `go`. In the air, ENTER or Ctrl+C once lands every drone gently. Either one a second time, however long after, cuts the motors and they drop. If our landing app on a drone stops answering in the air for about a second, every drone lands. `flight/gust_session.py` does the same, and the first press also stops the fans.
- **Don't run the full fan wall yet.** The team has it on hold until the fan power supply and fuse question is settled.
- Turn fan power on only after the Arduino is running. The fans jump to full speed whenever it restarts.
- No data or calibration flights until the team's Phase 0 rule page is approved.

## What's in here

| Path | What it is |
|---|---|
| `drones/fly_both.py` | Practice program. Checks both drones, then both hover and land together. |
| `drones/battery_test.py` | Practice program. Drone 1 hovers for 10 seconds on each battery, then it compares our two kinds of battery. |
| `drones/landing_test.py` | Practice program. One drone hovers low, then stops hearing us, to test that it lands by itself. Read [the steps](docs/lost-radio-test.md) first. |
| `shared/` | Settings, coordinates, clocks, the warning message and the log files. Every number lives in `shared/settings.toml`. |
| `flight/` | Flies one or two drones along a path, with the safety rules and the log. |
| `drone_app/` | The drone control app: one screen to set up, fly and stop a flight. Pretend drones, or one real one with `--real`. Real flights are switched off |
| `warning/` | Carries warnings to the follower by either of two routes, and tests both routes. |
| `sim/` | Runs a complete pretend gust to test our code. Its numbers are made up and are never a result. `sim.fly_room` flies in a pretend copy of our room, and `sim.trouble` shows where a drone ends up there if something goes wrong. `sim.warning_map` shows when a warning helps and when it comes too late. `sim.stress_analysis` tests our statistics: [docs/stress-test.md](docs/stress-test.md). |
| `analysis/` | Checks the logs, applies the discard rules, and works out the answers and charts. Its README lists the choices a person has to approve. |
| `control/` | The follower's controllers: PID, the learning controller, the response to a warning, and the freeze step. |
| `estimator/` | How the scout works out the wind from its own motion, in Python and in C for the drone. |
| `benchmarks/public_flights/` | A side check of our wind estimates on **other people's** real flights. Not our experiment and not our data. |
| `rig/` | Runs the fans, the flaps and the order of the gusts. Pretend unless you ask for real boards. Has a bench checklist. |
| `firmware/rig_controller/` | Arduino Mega program for the flaps and the fan hubs, with its own README. |
| `firmware/fan_pico/` | Raspberry Pi Pico program that sets each fan's own speed, with the wiring. |
| `claude_control/` | A web page on a Google Sheet to see and steer our three Claudes. It controls no drone, fan or motor. Not in Google yet. |
| `tests/` | Tests that use pretend drones. No radio needed. |
| `docs/ai-code-log.md` | Which code AI wrote, when, and from what prompt. |
| `docs/lost-radio-test.md` | The steps for people to test the landing on a real drone. |
| `docs/controller-design-note.md` | Why the controllers work the way they do, and which recordings they still need. |
| `docs/final-plan-settings.md` | The three changes that wait for the fair's safety committee, and how to switch them on. |
| `docs/trust-model.md` | The learned trust model, explained in plain words. Simulation only. |
| `docs/rig-firmware-spec.md` | What the rig program was asked to do (Nov 2026). |

New code goes in the folder it fits: `shared/` for what several programs need, `flight/` for flying paths and gust tests, `warning/` for the warning message's trip, `drones/` for the first practice program, `firmware/` for boards, `docs/` for notes about the code. Raw flight logs go in the team's Drive folder, not here.

## What has been tested

| Program | Simulation | Bench | Flight |
|---|---|---|---|
| `battery_test.py` | Yes, 10 tests with a pretend drone | No | **Not flown yet** |
| `fly_both.py` (this version, 31 Dec) | Yes, 74 tests with pretend drones | Not recorded | **Not flown yet** |
| `landing_test.py` | Yes, 7 tests with a pretend drone | No | **Not flown yet** |
| `rig_controller.ino` | Version 1.3: yes, the real program on a pretend Arduino | Compiled, uploaded, and answered `h` and `s` on 24 Nov. Changed the speed of fan columns C1 and C2 on 25 Nov. Servo and flaps: no record of a test. **All of that was version 1.** Version 1.2 (28 Dec) isn't on the Arduino yet. | Not used with a flight yet |
| `shared/` and `sim/` | Yes, 102 tests, whole pretend gusts, and flights in a pretend copy of the room | No | No |
| `sim/trust.py`, the learned trust model | Yes, 13 tests. Trained on guessed values, so no result yet | Never. Simulation only | Never |
| `control/` and `estimator/` | Yes, 79 tests, and whole pretend gusts | No. The wind estimate is part of the drones' app now, which builds and fits, but isn't on a drone | No |
| `benchmarks/public_flights/` | 16 tests with made-up flights. Also run on 237 public flights by other people: indoors the network didn't clearly beat the physics formula, outdoors it did, though we changed the outdoor question after one look at the data | No | Never flies |
| `analysis/` | Yes, 78 tests, 2,320 pretend gusts with a known answer, and a [stress test](docs/stress-test.md) | No | No real data yet |
| `rig/` and `fan_pico` | Yes, 111 tests (with the rig program), and whole pretend sessions and wind maps | No | No |
| `flight/` | Yes, 73 tests: every path and every rule that ends a flight | No | **Not flown yet** |
| `landing.c`, lands a drone that lost its radio | Yes, 12 tests run the real code in pretend drones | On both drones since 31 Dec, and it answers. It has never landed a real drone | **Not flown yet** |
| `flight/gust_session.py` | Yes, 37 tests, and a whole pretend block of 26 gusts | No | **Not flown yet** |
| `flight/phase0.py`, `rig/gust_map.py` and the whole calibration | Yes, 40 tests, and every Phase 0 step in a row, 123 pretend runs | No | **Not flown yet** |
| `drone_app/` | Yes, 110 tests with pretend drones and a stand-in for the radio, and checks in a real browser | No | No. Real mode has never run on a real drone |
| `warning/` | Yes, 26 tests: both routes with every delay | The drones' app is on both drones since 31 Dec, and it answers. No warning has been sent to a real drone | No |
| `claude_control/` | Yes, 22 tests on a pretend Google Sheet, and the page in a real browser with pretend data | Not in Google yet | Never. It has nothing to do with flying |

An earlier version of `fly_both.py` made our first two-drone flight on 27 Dec. Both drones hovered. The program cut the motors about 1 second into landing because Drone 2 drifted too far.

**When something goes wrong in the air:**

| Problem | That drone | The other drone |
|---|---|---|
| Drifts more than 0.3 m, or goes above 1 m | Lands gently | Lands gently |
| Stops sending readings but still hears us | Lands gently | Lands gently |
| Broken sideways position | Comes down gently and level, but may slide | Lands gently |
| Broken height or tilt reading | Motors cut, because it can't land without them | Lands gently |
| Loses its radio | Lands by itself after 1 second, with our app on it. Nobody can stop it then, not even with ENTER | Lands gently |
| Flips, or is on the floor with its motors on | Motors stop | Lands gently |
| Landing isn't working (1 m away, or 1.5 m up) | Motors cut | Lands gently |
| Someone presses ENTER or Ctrl+C once, or the keyboard is gone | Lands gently | Lands gently |
| Someone presses ENTER or Ctrl+C a second time | Motors cut, drops | Motors cut, drops |

If the computer freezes, or the program is killed, both drones land by themselves after 1 second. If the program has an error in the air, it still cuts both motors.

**A drone that loses its radio can still come down hard** if its battery dies. If it also doesn't know its own height, it can't land, and it keeps trying to hover. After a landing by itself its motors are locked until it's turned off and on.

This table is for `fly_both.py`. The landing by itself is our app on the drone ([how it works](flight/README.md)). **It has only been tested in simulation. Until it passes [the real test](docs/lost-radio-test.md) on both drones, don't count on it.**

**After any of these:** the program locks the motors and stops. Check both drones, then run it again. It never restarts them by itself after a problem, because that can twitch the props while someone is reaching for one.

**Battery limit:** `fly_both.py` won't take off if either drone is below 4.1 V. That's our working limit until we do a battery test, not a measured one.

## Run the tests (safe, nothing moves)

You need [uv](https://docs.astral.sh/uv/). From the main folder:

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m unittest discover -s tests -v
```

GitHub runs the same tests on every pull request.

## Run one pretend gust (safe, nothing moves)

```bash
uv run --python 3.12 python -m sim.run_gust --test T5 --gust G-fast
```

It writes a full log in `sim_runs/`. The numbers are made up, so they only test the code.

For a whole session of 18 gusts:

```bash
uv run --python 3.12 python -m rig.run
```

## The drone control app, with a pretend drone (safe, nothing moves)

```bash
uv run --python 3.12 python -m drone_app
```

It opens a page where you pick a flight, run the checks, type `go`, watch it and land it. **It uses pretend drones, unless a person starts it with `--real`.** See [drone_app/README.md](drone_app/README.md).

## Fly both drones (practice only)

Mac or Linux, with one Crazyradio plugged in and both drones on:

```bash
uv run --python 3.12 --with cflib python drones/fly_both.py          # full check: 10 restarts, then asks before flying
uv run --python 3.12 --with cflib python drones/fly_both.py quick    # short check: 1 restart, then asks before flying
```

**It refuses to fly two drones for now.** Nobody has decided where each one stands. A person fills in both spots under `[start_spots]` in `shared/settings.toml`, checks them, and sets `confirmed` to true. Then, before each flight:

- Both drones need a Lighthouse deck. Without one, a drone can't tell where it stands.
- Each drone has to hear both base stations at least half of the time, and never lose both at once for more than 0.25 s. It checks the last 5 seconds, before `go` and again right after. Under 80% it only warns. This is the same rule as in `flight/two_marks.py`, and its limits are our guesses, not measured.
- Each drone has to read within 0.2 m of its own spot, each way (forward or back, and left or right).
- The spots, and the drones themselves, have to be a little over 0.74 m apart, center to center. That leaves 1 cm if both drift 0.30 m toward each other. It doesn't cover a drone that keeps sliding after that, while it lands.

In the air, if either drone loses both base stations for 0.5 s, both land. That limit is the one `flight/` uses (`land_if_tracking_lost_ms`). The drone that lost them comes down level, because it may not know where it is, so **it can slide sideways**. The other one holds its spot. It never cuts the motors because of this, and it finishes the landing even if the stations come back. ENTER or Ctrl+C twice still cuts them.

To see if the extra radio messages for this are a problem, do the [props-off radio check](docs/lost-radio-test.md#props-off-the-extra-radio-messages) before two drones fly.

One drone alone (`battery_test.py`, `landing_test.py`) still starts on X 1 and needs none of this.

Both commands restart the drones, so the props may twitch before anyone types `go`. The drones' radio addresses are at the top of the file. It saves `fly_both_log.txt` and `fly_both_flights.csv` next to itself.

## Fly a path

See [flight/README.md](flight/README.md). To try it with pretend drones (safe, nothing moves):

```bash
uv run --python 3.12 python -m flight.fly_path --pretend --drones both
```

## How we work

1. One branch per task, named like `yourname/fan-control`. Never push to `main`.
2. Open a pull request. Say what changed and how it was tested: simulation, bench or flight.
3. A teammate looks at it before it's merged.
4. If AI wrote any of it, add it to `docs/ai-code-log.md`.
5. This repo is public. Never commit passwords, keys, emails, addresses, phone numbers or signed forms.
