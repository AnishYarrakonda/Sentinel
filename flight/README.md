# Flying the paths

This flies one or two drones along a line, circle, ellipse or helix, checks the safety rules 50 times a second, and saves a full log.

**Tested in simulation only, with pretend drones. It has never been flown.** The paths and most numbers in `[flight]` and `[flight_area]` in `shared/settings.toml` are still proposed.

## Before anyone flies this

- A person types `go` for every flight, with our adult supervisor in the room and everyone clear, wearing safety glasses.
- Measure the clear flying area and fill in the three unknown numbers in `[flight_area]`. The program refuses to fly until then.
- Flights that count need the Phase 0 page approved. Until then it only does practice flights, and names the log `Practice-path`.
- Both drones need a Lighthouse deck and a set up, calibrated Lighthouse.
- Try one drone alone first, then both far apart (1.5 m), then near (0.75 m).

## Commands

```bash
uv run --python 3.12 python -m flight.fly_path --pretend --drones both    # safe, no radio
uv run --with cflib python -m flight.fly_path --path circle               # practice, the follower alone
uv run --with cflib python -m flight.fly_path --path circle --drones both # practice, both
uv run --with cflib python -m flight.fly_path --phase0 path --path circle --follower-battery B1
```

A `--phase0` flight goes around two extra times. The first and last lap don't count, because the drone speeds up and slows down in them.

## One drone between the two X's

`two_marks.py` is practice for one drone alone, 0.4 m high with the fans off. `hover` goes up over X 1 and lands there. `trip` goes up over X 1, across to X 2 and lands there. Do the hover first: it also says if one motor works harder than the others. Point the front of the drone (the antenna side) at X 2.

```bash
python -m flight.two_marks trip --drone 2 --pretend                          # safe, no radio
uv run --python 3.12 --with cflib==0.1.34 python -m flight.two_marks hover --drone 2
uv run --python 3.12 --with cflib==0.1.34 python -m flight.two_marks trip --drone 2
```

On top of the checks below, it looks at each base station by itself. The limits are our guesses:

| When | What | What it does |
|---|---|---|
| Before `go` | A station is heard less than 50% of the time | Won't fly |
| Before `go` | A station is heard less than 80% of the time | Says so, but can fly |
| Before `go` | Both were gone at once for more than 0.25 s | Won't fly |
| In the air | The position jumps more than 10 cm between two readings | Lands gently over the newest reading. If that reading is false, it slides sideways as far as the jump |
| In the air | One station is gone, the other still there | Flies on, and says so after landing |
| In the air | Both gone for 0.5 s | Comes down level, may slide |

It uses the drone's own Lighthouse numbers, with X 1 as zero, not the fan wall coordinates. If a base station or an X moves, change `MARKS` in the file.

The jump check only looks sideways. A jump of more than 1 m cuts the motors, because of an older rule below, and the drone drops. So keep people and anything breakable at least 1.5 m from both X's. That distance is a guess, not measured.

## Phase 0 in front of the fans

`phase0.py` flies one drone on plain PID. It's the follower with no warning, except where the table says so. Leave out `--real` for a pretend run.

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m flight.phase0 path --path circle --speed low
uv run --with cflib --with pyserial python -m flight.phase0 path --path circle --speed low --battery B1 --real
```

| First word | Phase 0 page | What it does |
|---|---|---|
| `path` | Steps 4 and 6 | Takes off, starts the fans with the flaps open, waits for steady wind, then counts 5 full laps. `--pattern half_on` picks other fans |
| `battery` | Step 3 | Hovers through G-med gusts until the battery is low |
| `lean` | Before the 40 gusts | The three main gusts, to see how far the drone leans |
| `spread` | The 40 gusts | G-med gusts on the path. One battery isn't enough, so it says how many are left |
| `brace` | Item 13b, after the 40 gusts | G-med gusts with the reference warning. The lean it causes goes up in small steps from 0. See below |
| `scout` | Item 13c | The **scout** alone on its path in G-med gusts, with the wind sensor beside it. See below |
| `order` | Step 4 | Prints the 12 runs of one speed in shuffled order, with the random seed |

The real mode has never run. It refuses while the fan wall is on its safety hold or before the Phase 0 page is approved. To rehearse every step in simulation: `python -m sim.calibration_day`.

### Three recordings for the controller (item 13)

Pretend versions. Nothing moves:

```bash
uv run --python 3.12 python -m flight.fly_path --pretend --phase0 steps
uv run --python 3.12 --with-requirements requirements.txt python -m flight.phase0 brace --path circle
uv run --python 3.12 --with-requirements requirements.txt python -m flight.phase0 scout --path line
```

**a. 5 cm steps** (`steps.py`, fans off). The follower hovers. The spot it is told to hold jumps 5 cm toward the fans and back, 10 times, with 3 s after each jump. `events.csv` has a `step_sent` row for the moment each new spot went to the radio. The time from there to the change in `command_pitch_deg` and `pitch_deg` is the delay from command to lean. The computer doesn't aim ahead here, because a jump isn't a speed.

**b. Warning lean raised slowly** (`brace`). Every gust gets the same reference warning, through the same code as in the main tests. Only the size of the lean changes: 0 degrees first, then 1, 2, 3, 4 and 5, with 5 good gusts at each. They are never shuffled, so a big lean only comes after the smaller ones. A `lean_chosen` row in `events.csv` says which lean each gust had.

- `--early 150` starts the lean 150 ms before the gust should arrive. 150 is only an example. To compare times, fly it again with another one.
- One battery isn't enough. The program says how to go on, such as `--done 12`. If the drone landed early because it drifted or leaned too far, look at the log before you go on.
- It needs numbers from step 7 (the G-med `travel_time_main_ms` and `reference_strength_m_s`) and from the route test (`warning.radio_hop_ms`). Without them it refuses.

**c. Scout on its path** (`scout`). It saves the scout's motion and the wind sensor on the same clock, so we can check if the wind estimate still works while the scout moves. If the scout's wind app is off, the estimate can be worked out later from the log. **The sensor stands 0.20 m beside the scout's spot.** On the line the edge of the drone stays 0.13 m from it, but on the circle and helix only 0.01 m, and on the ellipse 0.03 m. So a real flight refuses any path that comes closer than `flight_area.min_gap_to_things_m` (0.10 m), here and in a whole gust session. That doesn't count drift, so the sensor can still be hit on the line.

**No real scout recording is allowed on any path for now**, the line included, until the team settles where the sensor stands (TD123). `phase0_flight.real_scout_recording_allowed = false` in the settings makes the program refuse. Only a person changes that.

The number of degrees, gusts and seconds are in `[phase0_flight]` and are proposed. `analysis/` works out the answers, see [analysis/README.md](../analysis/README.md). It has only read pretend recordings.

In the air: **ENTER or Ctrl+C once lands every drone gently. Either one a second time, however long after the first, cuts every motor, so the drones drop.** They count together, so one of each also cuts. Don't hold them down: the keys repeat, so it can count as two. `drones/fly_both.py` works the same way.

The motors are locked after every flight. Turn each drone off and on before the next one.

## What it checks

**Before it connects:** the path, plus 0.30 m of error, plus the drone's own size, has to fit between the flaps, the walls, the ceiling, the floor, the other drone and the edge of tracking.

**Before `go`, and again right after:** battery at least 4.1 V, steady Lighthouse tracking, readings arriving, the drone on its start spot and facing downwind, not locked or tipped over, our landing app answering, and the standard controller.

**In the air:**

| Problem | That drone | The other drone |
|---|---|---|
| More than 0.30 m from its spot | Lands gently | Lands gently |
| No readings for 1 second | Lands gently, if it can still hear us | Lands gently |
| Lighthouse gone for 0.5 s, or a broken sideways position | Comes down level, may slide | Lands gently |
| Battery under 3.6 V for 1 second | Lands gently | Lands gently |
| Our landing app stops answering for about 1 second | Lands gently | Lands gently |
| Broken height or tilt reading | Motors cut. It can't land without them | Lands gently |
| Flipped, 1 m off its spot, or nearly at the ceiling | Motors cut | Lands gently |
| Radio gone completely | Lands by itself, with our app on it. See below | Lands gently |
| ENTER or Ctrl+C a second time | Motors cut, drops | Motors cut, drops |
| ENTER or Ctrl+C once, a closed window, a program error, or a flight that is too long | Lands gently | Lands gently |

## If the computer freezes, or the radio is lost

The drone lands by itself. The maker's software can't do that, so it needs our app on the drone (`warning/drone_app/src/landing.c`). The computer tells the drone "I'm still here" 5 times a second. When the drone hears nothing:

1. After 0.4 seconds it stays on its spot.
2. After 1 second it comes down at 0.3 m/s, turns its motors off and locks them. It only does that when it reads as down (under 0.10 m), or 3 seconds after it should have been, for example if it came down on a bed. So a wrong height reading could stop them too early. If it doesn't know its sideways position, it comes down level and may slide.

Once it starts landing it ignores flying commands, even if the radio comes back. The emergency stop (ENTER twice) still works, **but only if the drone can hear it. With the radio gone, nobody can stop it, so stay clear.**

**It still drops if** our app isn't on it, the battery dies, or it doesn't know its own height. These programs check for the app before `go` and refuse to fly without it. In the air, they land every drone if an app stops answering. The second is counted from the first "I'm still here" without an answer, so a delay in our own program isn't blamed on the app.

If our own program keeps failing, it stops talking on purpose, so the drones land by themselves. It keeps the radio open until they must be down, because closing the radio sends "no thrust".

**Tested in simulation only. Until the app is built, put on both drones and tested for real, don't count on it.**

## How it works, simply

- **A plan is only math** (`paths.py`). Give it a time and it gives a spot. The same math tells the drone where to go, checks how far off it is, and fills in the log.
- **We aim a little ahead.** The drone's controller only pulls toward the spot it's given, so on a moving path it always trails behind, about 0.15 m at 0.3 m/s. We send the spot it should reach 0.5 seconds later, which cancels that.
- **Noticing lost tracking.** The drone's own "Lighthouse works" answer changes only once a second. We watch the raw angles instead. If they stay exactly the same, no new beam arrived. This looks at one of the deck's four sensors, so it could give a false alarm if only that sensor is blocked. Check it on the bench.
- **Matching the clocks** (`drone_clock.py`). The quickest reading took about half of the quickest ping, which gives the difference between the two clocks to within a few milliseconds.

| File | What it does |
|---|---|
| `fly_path.py` | The program a person runs for a path in still air |
| `steps.py` | The 5 cm steps of `fly_path.py --phase0 steps` |
| `two_marks.py` | Practice with one drone between the two X's on the floor |
| `phase0.py` | The program a person runs for Phase 0 flights in wind: one drone |
| `gust_session.py` | The program a person runs for gusts: fan wall, drones, warning and controller together |
| `flight.py` | One flight, step by step |
| `safety.py` | The rules in the table above |
| `paths.py`, `room_check.py` | The four paths of Addendum 1 and the line across the wind (`across`), and whether they fit. A real flight refuses `across` until the SRC allows it: [docs/final-plan-settings.md](../docs/final-plan-settings.md) |
| `radio_drone.py` | The only file that talks to a real drone |
| `drone_clock.py` | Drone time to shared time |
| `gust_side.py`, `gust_marks.py` | The drones' side of a gust test, and marking gusts that break a rule |
| `pretend.py` | Pretend drones for the tests |
| `pretend_landing.py` | A pretend copy of the drones' own landing code. A test checks it does the same |

## A whole gust session

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m flight.gust_session --gusts 6   # pretend, nothing moves
uv run --with cflib --with pyserial python -m flight.gust_session --real --plan gust_plans/main.json
```

**Tested with a pretend fan wall and pretend drones only.** The real mode has never run. It refuses to start while the fan wall is on its safety hold, without a wind sensor (except for practice), before the Phase 0 page is approved, or while any number it needs is unknown.

It also refuses a path where the edge of the scout comes within 0.10 m of the wind sensor (`flight_area.min_gap_to_things_m`). With the sensor 0.20 m beside the scout's spot, that's every path but the line, unless the scout hovers (`run.scout_moves = false`). A pretend session only gives a warning. Drift isn't counted, and it isn't checked if `wind_sensor.kind` is `none` or in `fly_path.py`, so keep the sensor away then.

One flight goes like this:

1. It checks every setting, then connects to both drones, then asks for the fan power.
2. A person types `go`. Both drones take off and start their path. Then the fans start.
3. For each gust: steady fans, a random wait of 8 to 14 s that ends when the follower passes the same spot of its path, the flaps open, 4 seconds of measuring, one row in the log.
4. After each gust the controller goes back to its starting numbers. The next test's controller takes over before the random wait, so nothing hints at when the flaps will open.
5. It lands when the plan is done, less than 45 seconds of flying time is left, the batteries are low or the next gust needs the other spacing. The next flight goes on from there.

If the drones have to land for any reason, the fans stop and the flaps close right away. If the fan wall has a problem, the drones land.

**Not finished:** on a real scout, nothing decides "that was a gust" yet. `warning/gust_watch.py` has the rule in Python, and the pretend scout uses it. It still has to be written into the drone's own app, next to the wind estimate.

## Gust marks

`gust_marks.py` never deletes a gust. It writes the reason in `discard_reason`, and it doesn't look at which test the gust came from. It covers lost radio packets, more than 0.15 m off before the gust, the tilt limit, tracking gone for more than 50 ms, battery out of range, and flights that ended early. The missing flap switch and the wind before a gust are checked elsewhere.

## Pages used (Crazyflie firmware 2026.08, cflib 0.1.34)

- [Which commands a drone accepts, and what it does when they stop](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/docs/functional-areas/sensor-to-control/commanders_setpoints.md)
- [The drone's own safety supervisor](https://github.com/bitcraze/crazyflie-firmware/tree/2026.08/docs/functional-areas/supervisor) and [its code](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/src/modules/src/supervisor.c)
- [How readings are sent](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/docs/functional-areas/crtp/crtp_log.md)
- [The standard position controller](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/src/modules/src/controller/position_controller_pid.c) and [its settings](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/src/platform/interface/platform_defaults_cf2.h)
- [Lighthouse on the drone](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/src/modules/src/lighthouse/lighthouse_core.c)
- [cflib](https://github.com/bitcraze/crazyflie-lib-python), the Python library that talks to the drones
