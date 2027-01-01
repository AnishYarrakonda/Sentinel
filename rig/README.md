# rig: runs the fan wall and the gusts

> ⚠ **Opening the Arduino's USB port restarts it, and the fans can jump to FULL SPEED while it starts.** The Serial Monitor does this too, and so does every program here that uses real boards. Turn the fan power on last and off first.

> ⚠ **The full fan wall is on hold** until the fan power question is settled. `fans.full_wall_allowed = false` in `shared/settings.toml` makes the gust runner refuse real boards. Only a person changes that.

**How it has been tested:** in simulation only. Never with a real Arduino, Pico, fan or flap.

## Try it (safe, nothing moves)

```bash
uv run --python 3.12 python -m rig.run --gusts 18
```

This runs a pretend session of 18 gusts and writes a log in `sim_runs/`. Its numbers are made up and are never a result.

## What is in here

| File | What it does |
|---|---|
| `patterns.py` | Which fans run. The patterns are drawn in `shared/settings.toml` |
| `plan.py` | The shuffled order of the gusts, and which ones are done |
| `boards.py` | Talks to the Arduino and the Picos, and stops them all |
| `reference.py` | Turns the flap switch into the reference warning |
| `session.py` | The gust runner: fans, random wait, flaps, log |
| `wind_sensor.py` | Turns the wind sensor's numbers into m/s and logs them |
| `wind_map.py` | Records the wind with no gusts and no drones, for Phase 0 |
| `gust_map.py` | Gusts at the wind sensor with no drones, for Phase 0: the gust grid and the travel times |
| `run.py` | The command that starts a session |
| `bench.py` | Two small programs for the workbench |
| `real_ports.py` | Real time and real USB ports. The only file that can reach hardware |
| `pretend.py` | A pretend fan wall for testing |

People at the workbench follow [BENCH-CHECKLIST.md](BENCH-CHECKLIST.md).

## What happens in one gust

1. The fans go to this gust's speeds. For the lopsided gust, the bottom two rows go to 0.
2. It waits until the fans are steady.
3. It waits for the drones to be ready, then a **random 8 to 14 seconds**.
4. It tells the Arduino to open the flaps. A switch closes when they are fully open. **That moment is time zero.**
5. It waits until the 4 second window is over and writes one row in `gusts.csv`.
6. If the switch never closed, there is no time zero. The gust is thrown out and done again.

## The order of the gusts

A block has every condition once, in random order. That way, a slow change such as a warmer room hits every condition about equally.

| Kind | Per block | What | 80 blocks |
|---|---|---|---|
| `main_with_delays` | 26 | 6 tests x 3 gusts, plus the 8 delay tests | 2,080 |
| `spacing` | 3 | T4, T5 and T6 with the follower at 0.75 m | 240 |
| `main` | 18 | Only the 6 tests x 3 gusts | 1,440 |

**Use `main_with_delays`, then `spacing`: together 2,320, the approved total.** Addendum 1 wants the delay tests in the same blocks as the main gusts they are compared with. `main` alone is there in case the delay tests get cut. If only the 300 and 600 ms reference tests are cut, empty `delay_sweep_reference_ms` and set the block size to 24.

If a flight can hold only one controller, set `one_controller_at_a_time = true`. Then the PID gusts of a block stay together (9), and so do the learning ones (9 or 17). Which goes first is random.

```bash
uv run --python 3.12 python -m rig.plan make gust_plans/main.json --kind main_with_delays
```

The file keeps the random seed. A second file next to it notes what happened to each gust, so a session can stop and go on another day. If a discard rule throws out a gust later: `python -m rig.plan redo gust_plans/main.json 17 off_spot_before_gust`. For all gusts the analysis threw out at once: `python -m rig.plan redo_all gust_plans/main.json analysis_out/tables_and_charts/fly_again.csv`. Running it twice does no harm.

## One stop for everything

These all send stop to the Arduino **and** every Pico: ENTER, Ctrl-C, a drone that has to land, a board that goes quiet, restarts, or reports a problem, fans that don't get steady, or a mistake in our code. The flaps close and the fans go to 0. Then it checks that each board confirmed. If one didn't, it says **turn the fan power off**.

If the computer freezes, nobody can send stop. So each board stops by itself after **1 second** without a message.

What software can't fix:

- If the Arduino's USB cable comes out, the Arduino has no power. The flaps may stay where they are.
- If a Pico's cable comes out, its fans may go to **full speed**. See the [Pico README](../firmware/fan_pico/README.md).

That is why one person stands at the fan power switch the whole time.

## Who may know when the flaps open

Only the reference warning. In the other tests the follower must not get any hint, or the comparison is worthless. So `session.py` only listens for the switch during a gust with a reference warning, and it never tells the flight side how long the wait is. The flight side gets the switch time after the window is over, for the log. Tests check this for all six tests.

The reference warning makes one radio trip less than the scout's, so it waits one trip (`warning.radio_hop_ms`). Then both are equally fresh.

## The wind sensor

**Not tried with a real sensor, and we don't have one yet as far as we know (F3).** So `kind = "none"` in `[wind_sensor]` in `shared/settings.toml`. Then `wind.csv` stays empty and every session warns that its gusts can't count as data: the plan throws out gusts with too much wind beforehand, and nobody could check that.

The Arduino reads the sensor 100 times a second, on the same clock as the flap times. `wind.csv` gets every gust from the start of its random wait until the 4 second window is over. `wind_raw.csv` keeps the sensor's own numbers, so the speeds can be worked out again after a new calibration.

**Missing is never calm.** A reading we can't trust gets an empty `wind_m_s` and a reason in `wind_raw.csv`:

| Reason | What happened |
|---|---|
| `not connected` | A wire is off. The Arduino tests both pins for that at every reading |
| `voltage below still air` | No power, or it is still heating up |
| `voltage too high`, `temperature out of range` | A wrong wire or a broken sensor |
| `stuck` | The same number for 3 seconds or more, **and it didn't change when the gust came** |
| `can't tell if stuck` | The same number, but no gust could reach the sensor. The flaps didn't open, or the sensor isn't in front of a running fan |

Very calm air can also give the same number for a long time. So the gust is the test: if the number moves after the flaps open, the sensor works and the calm readings count.

If most readings in the last second before a gust are bad, the screen says so right after that gust. The gust isn't thrown out here. The analysis decides.

**Wiring (planned sensor: Modern Device Rev P). UNTESTED.**

| Sensor pin | Goes to |
|---|---|
| GND | GND of its own power adapter **and** a GND pin on the Arduino Mega |
| +V | Its own 12 V adapter, about 40 mA. The maker says 10 to 12 V in one place and 9 to 12 V in another |
| OUT | Arduino Mega pin **A0** (0 to 3.3 V) |
| TMP | Arduino Mega pin **A1** (0 to 3.3 V) |

⚠ **12 V on A0 or A1 breaks the Arduino.** Check the wires twice before the adapter goes in.

The speed formula is [the maker's](https://moderndevice.com/blogs/documentation/calibrating-the-rev-p-wind-sensor-from-a-new-regression), for an average sensor near 25 °C. Two numbers have to be measured on ours: the Arduino's real 5 V (`board_5v_v`) and the sensor's voltage in still air (`zero_wind_v`). A session with a sensor won't start without them. A different sensor needs one small class in `wind_sensor.py` and nothing else.

The readings go to the log and nowhere else. The sensor feels every gust, so the flight side never sees them.

## Phase 0 wind maps

**Simulation only. The Phase 0 page is a draft, and nobody has approved it.** The steps come from steps 2 and 5 of that page. Nothing moves with this:

```bash
uv run --python 3.12 python -m rig.wind_map --points grid --pattern all_on --speed medium
```

| `--points` | Where the sensor goes | Points |
|---|---|---|
| `check` | The scout's spot and the follower's spot (step 2) | 2 |
| `grid` | 0.75 to 2.75 m from the flaps, 0.4 m to each side, every 20 cm, 1.20 m high | 55 |
| `low` | The same area every 40 cm, 0.90 m high. For the all-on pattern | 18 |
| `heights` | The follower's spot, 0.80 to 1.30 m high | 6 |

At every point:

1. Fan power off, blades still. A person types `off`.
2. The person moves the sensor. Everyone out, glasses on, fan power on. The person types `go`.
3. The flaps open and stay open, and the fans go up. It waits until they are steady, then 5 seconds more (`air_settle_s`). At the first real point, look at when the wind stops rising, and change the 5 if it takes longer.
4. It records for 30 seconds, with the sensor's position in every row. `gust_number` stays empty.
5. The fans go to 0 and the flaps close. The point is saved right away.

- `--speed` is low, medium or high: 40, 60 and 80 percent. **These are starting guesses, not measured.** The maps use the one picked as medium. Put that one in `run.fan_percent`.
- **One run is one pattern at one speed.** The run is called `..._Phase0-map_run##`, which is the name `analysis/` looks for. Use a new run for every pattern and speed.
- **ENTER, Ctrl-C, or anything but the exact word stops everything.** So does everything in the list above. A half-recorded point is kept but never counts.
- It says how to go on later, such as `--from 12`. The analysis puts runs with the same pattern and speed together.
- With the fans on, a number that never changes in the whole 30 seconds counts as `stuck`. A shorter calm moment doesn't.
- If the sensor gives nothing, it asks for the point again, once. Then it stops.
- `--real` refuses until all of these are true in the settings: the fan hold is lifted, the Phase 0 page is approved (`flight.phase_0_page_approved`), and `run.purpose` is `calibration`. Only a person changes those. It also refuses while `air_settle_s` or the fan speed is unknown.

## Flying with it

The flight program makes a `GustRunner` and gives it an object with the 5 methods at the top of `session.py`. `NoDrones` is the smallest example.

```python
runner = GustRunner(settings, rig, time, flight, log, plan, simulated=False)
reason, not_confirmed = runner.run(18)
```

The flight program has to ask a person for `go` first. `GustRunner` doesn't ask.

## Not done yet

- Real boards, a real fan, real flaps.
- A real wind sensor, and a real wind map.
- For the maps: the fan speeds and the 5 second wait are guesses. Step 2 and the first real point check them.
- The hubs show the speed of only one fan each, from the bottom row. In the lopsided gust those are off, so the waiting time is the only check on the other fans.
