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
| `pretend_boards.py` | The Arduino (same replies as rig program 1.2) and the Picos |
| `pretend_drones.py` | The scout and the follower |
| `pretend_paths.py` | Line, circle, ellipse and helix |
| `run_gust.py` | The computer, and the command you type |

## What is too simple

- Wind goes in a straight line at one speed. No swirls, no walls, no air pushed around by the drones.
- A drone is a dot that leans instantly. The sim doesn't give turn rates or acceleration, so those log columns are empty.
- `sim.run_gust` uses stand-ins, so there **T4 to T6 fly the same as T1 to T3.** To fly the real controller code, use `python -m control.pretend_gust`.
- The scout's wind estimate is the true pretend wind plus noise.
- There are no safety rules here (0.30 m limit, lost radio). Those belong in the flight code.
- Only the fan pattern `all_on` works here. The lopsided gust turns the bottom two rows off.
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
