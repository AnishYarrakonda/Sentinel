# sim: a pretend gust, for testing code

> **This does not predict what the real drones will do.** Most of its numbers are made up. Never use its output as a result, in the notebook, on the board or anywhere else. Every log it writes says `simulated = 1` and has `SIM` in its name.

It runs one whole gust with pretend fans, flaps, boards, radio and drones, and writes the same log files a real run would. That lets us find mistakes in our code before any hardware moves. It can't move hardware: a test checks that nothing here opens a radio or a USB port.

From the main folder of the repo:

```bash
uv run --python 3.12 python -m sim.run_gust --test T5 --gust G-fast --delay 100
```

The log lands in `sim_runs/`. Any setting can be changed, for example `--set sim.radio_loss=0.1` or `--set sim.flaps_stuck=true`. Add `--help` for the rest.

## What happens in a run

1. The computer turns the pretend fans on and checks every clock.
2. It waits until the fans are steady, checks the clocks again, then waits a random 8 to 14 seconds.
3. It tells the Arduino to open the flaps. The switch closes when they are fully open. That is time zero.
4. The gust travels downwind and reaches the scout, then the follower.
5. In a scout test, the scout warns. In a reference test, the computer sends the flap switch time in the same kind of message.
6. The follower leans a little when it expects the gust.
7. It logs 5 seconds, stops the fans and saves everything.

Waiting isn't real: 20 pretend seconds take less than one.

| File | What it pretends to be |
|---|---|
| `world.py` | The clock, the cables and the radio, with delays and lost messages |
| `wind.py` | The fans, the flaps and the gust |
| `pretend_boards.py` | The Arduino (same replies as rig program 1.3) and the Picos |
| `pretend_drones.py` | The scout and the follower |
| `pretend_paths.py` | Line, circle, ellipse, helix, and the line across the wind |
| `run_gust.py` | The computer, and the command you type |
| `room.py` | The walls, the furniture and what each base station can see |
| `fly_room.py` | A flight in that room, and a picture of it from above |
| `trouble.py` | Where a drone ends up in that room when something goes wrong |
| `dodge.py` | An idea, not in the approved plan: the follower climbs out of a gust's way instead of bracing |
| `stress_analysis.py` | Thousands of pretend experiments that test our statistics, not the drones: [docs/stress-test.md](../docs/stress-test.md) |
| `warning_map.py` | When a warning helps the follower, and when it comes too late |
| `warning_map_inputs.toml` | The numbers that map starts from. All guesses today |

## A flight in the real room

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m sim.fly_room --path ellipse
```

It checks every path against the room, flies one pretend gust with the real flight code, and saves `room_from_above.png` next to the log. `--check-only` skips the flight and the picture.

For each path it says how much room is left if a drone is already at its 0.30 m limit, and what blocks each base station's view.

**The furniture, the room's length and the shape past the cooler are guesses.** They are in `shared/settings.toml`, marked GUESS, under `[sim.furniture]`, `[sim.room_shape]` and `[sim.stands_in_for]`. After measuring something, put the real number there and run it again. The white cabinet matters most, because it hid a real drone from base station 2 on 30 Dec. It was moved that day and its new spot isn't measured, so it is **left out of the pretend room**. Until it's back in, "sees everything" says nothing about the cabinet.

A floor lamp stands beside the follower's spot and should be moved. `--as-it-is` checks the room with the lamp still there.

What it leaves out:

- Everything is a box. The fan wall is one solid block, without its base board.
- A base station is a point that sees in every direction. The real one has a limited angle, so it also has to be aimed. The range is checked by `flight/room_check.py`.
- One drone never blocks the view of the other. People and cables don't exist.
- The flight itself doesn't bump into anything, and wind goes through furniture.

## When something goes wrong

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m sim.trouble --path ellipse
```

Two pretend drones fly with the real safety code. One of them lands early, gets pushed, loses its radio (with and without our landing app) or loses Lighthouse, at 6 moments of a lap. It prints how far each one ends up from where the trouble began and what it touches first, and saves a picture. It takes about 40 seconds.

Each case runs in still air, and in a gust that never stops. The second is the worst case, because normally the flaps close and the fans stop.

- The size of the push and how far a drone slides are made up. The list shows what can go wrong, not how likely it is.
- A drone that touches something stops there. What happens after a crash isn't simulated.
- A drone whose motors stop keeps its sideways speed while it falls. It doesn't tumble.

## How much to trust a warning

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m sim.trust
```

Trains a tiny network that picks how hard the follower leans for each warning, and compares it with a fixed trust. About 3 minutes, or half a minute with `--gusts 150`. It's the approved plan's side study, in simulation only, and today's numbers are placeholders. `trust_gusts.py` flies the gusts, `trust_ranges.toml` lists the guesses to replace with measured values, and [docs/trust-model.md](../docs/trust-model.md) explains it in plain words.

## Dodge or brace? (an idea, not in the approved plan)

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m sim.dodge
```

The scout hovers in front of the fans and the follower flies back and forth across the wind. After a warning it either braces with our real warning code, or climbs out of the wind, waits and comes back. It prints how often the dodge is too late, how far each choice ends up off the line (height counts), what a longer wind average does to the warning, and what changes if a guess is wrong. It takes about a minute and saves a table and a picture in `sim_runs/`.

- The wind, the push, and how fast a drone climbs are guesses. The top climb speed and the height control numbers are the maker's.
- The brace was tuned on G-med only (`--tune`). The dodge climbs until the wind is down to 10%.
- The longer wind average is a stand-in for methods that look at 1 second of data at a time. It isn't a trained model.
- The dodge is steered by our own numbers, so nothing here can fly it on a real drone. It would also need the 0.30 m landing limit to follow the new height.

## When a warning helps

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m sim.warning_map
```

It flies pretend gusts with our real controller, warning and arrival time code, for 5 wind speeds, both spacings and added delays from 0 to 600 ms. Every gust is flown with and without the warning, with the same luck. Then it tries 100 other sets of numbers, to show how much the answer moves if our guesses are wrong. It saves two charts and the tables in `sim_runs/`. The full run takes about 5 minutes. `--quick` takes about one.

**Today every number in it is a guess, so its charts say PLACEHOLDER.** They follow the rule at the top of this page.

After Phase 0:

1. Put the measured numbers in `sim/warning_map_inputs.toml`, and change each `GUESS:` to `measured:`.
2. Fill in the tuned numbers in `shared/settings.toml`, as for the main tests.
3. Run `python -m sim.warning_map --freeze v1` **before the first main test**. It saves `predictions/v1.json` with its date, and it refuses if anything it needs is still a guess. Commit the file the same day.
4. After the main tests, `python -m sim.warning_map --show predictions/v1.json --flights analysis_out/gusts_measured.csv` draws the real flights over the saved prediction.

The approved plan asks for this prediction: the added delay where the benefit reaches zero, frozen before the main tests. **A person has to change the rule at the top of this page first**, because it doesn't allow simulator output anywhere, not even as a prediction.

What to know when reading it:

- It uses the approved measure, the average distance from the commanded spot. A drone trails its moving path even with no gust, and that counts as error too. A lean can hide some of that trailing, which looks like help against the gust. The table "Where the error comes from" separates the two.
- The warning lean is tuned on G-med with PID only, as planned, before any other gust is flown.
- Until a team member picks the gust type for the delay sweep, the map shows G-slow, because it moves the pretend drone most. The tables have all three.
- Like in the real flight code, a first message that comes after the gust should have arrived gets no lean, so the benefit drops straight to zero there. A late second message (how long the gust lasted) still counts if the first came in time.
- Everything under "What is too simple" applies here too.

## What is too simple


- Wind goes downwind at one speed, spreads, and gets rough at the edges. The furniture and walls don't block it, no air comes back from the far wall, and the drones don't push any air around. The follower doesn't feel the scout's own air.
- The shape of the wind copies measurements of another fan array (see `wind.py`). Our fans, flaps and wall are different, so the numbers are still guesses until Phase 0.
- A drone is a dot. It takes a moment to lean, but there are no motors, no spinning and no ground effect. How long it takes and how hard wind pushes it are made up.
- The sim doesn't give turn rates or acceleration, so those log columns are empty.
- `sim.run_gust` uses stand-ins, so there **T4 to T6 fly the same as T1 to T3.** To fly the real controller code, use `python -m control.pretend_gust`.
- The scout's wind estimate is the true pretend wind plus noise.
- There are no safety rules here (0.30 m limit, lost radio). Those belong in the flight code.
- Only the fan pattern `all_on` can be chosen in `sim.run_gust`. The lopsided gust turns the bottom two rows off.
- Every hub shows the average speed of the whole wall. `rig/pretend.py` has a closer copy, and it can run whole sessions.

## Trying your own code

```python
run_gust(sim_settings({'run.test': 'T5'}), 'sim_runs', controller=mine, estimator=mine_too)
```

`controller(drone, spot, spot_speed)` returns the wanted acceleration (x, y, z) in m/s². `estimator(drone)` returns a wind speed in m/s. The two stand-ins at the top of `pretend_drones.py` are examples.

## Problems this showed in rig program 1.1

Version 1.2 fixes 1 and 2. `rig/` handles 3 by judging the hub speeds itself.

1. **During a gust it doesn't report the flap switch until the flaps close again.** For the 800 ms gust, the reference warning would leave about 0.7 s after the flaps open, much too late to be fair. `sim.switch_sent_during_gust=false` brings the old behavior back.
2. **No command just asks for the time.** Now `t` does.
3. **"Settled" only works if the Arduino's own fan speed is above 0.** And it never works if a hub's own fan is off.
4. **Its microsecond counter goes back to zero every 71.6 minutes.** `clocks.py` handles that, and the pretend Arduino does it in every run.

## Rehearsing calibration day

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m sim.calibration_day --quick
```

Runs every Phase 0 step in order with the commands a person types, then the analysis, and stops at the first command that fails. About 45 seconds, or 3 minutes without `--quick`. The numbers are made up and are never a result.
