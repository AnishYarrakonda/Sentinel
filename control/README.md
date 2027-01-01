# control: how the follower flies

This decides where to tell the follower to go. It covers all six tests (T1 to T6). Why it works this way is in [the design note](../docs/controller-design-note.md).

**How it has been tested:** in simulation only. Not on the bench, not in flight. The simulator's numbers are made up, so nothing here says how well it flies.

| File | What it does |
|---|---|
| `follower.py` | Puts the pieces together. The flight code only talks to this file. |
| `pid.py` | The baseline: the drone's own standard PID, with its settings written down. |
| `learning.py` | The learning part: guesses what is pushing the drone and leans against it. |
| `warning_response.py` | The small lean when a warning arrives. |
| `freeze.py` | Locks every number before the main trials. |
| `train.py` | Fits the learning part to recorded flights. |
| `pretend_gust.py` | Flies one pretend gust with all of this. |

## The three pieces, in plain words

**PID.** The drone comes with it. It looks at how far off it is and how fast it's moving, and leans to fix that. It only reacts after it has been pushed. Every test uses it.

**The learning part (T4 to T6).** From the drone's lean we know how its speed should change. If the speed changes differently, something is pushing it. The learning part keeps a running guess of that push and leans the other way. It gets better during the gust, then goes back to the same starting numbers before the next one.

**The warning response (T2, T3, T5, T6).** If a warning says a gust is coming, lean into the wind just before it arrives, hold, then fade out.

## What keeps it fair

- The warning response is the same code with the same numbers for PID and the learning controller. A test checks that the lean is identical.
- With no warning it adds exactly 0. A test checks that T2 without a warning sends exactly the same commands as T1.
- Nothing here is ever told when the flaps open or when the next gust starts. The reset has to come at the same time after every gust, in every test, so it can't be a hint either.
- The warning comes in two messages: a gust is coming, and later how long it lasted. **The second one counts even if the gust has already reached the follower**, as long as the first one came in time. If the lean had already started to fade, it comes back. A first message that comes too late gets no lean. The rule is the same for both warnings and both controllers.
- Both parts can answer the same gust. The learning part only fills in what the warning's lean doesn't cover, so the push isn't answered twice.

## What keeps it safe

| Limit or problem | What happens |
|---|---|
| Learning part | Never adds more than 5 degrees |
| Warning | Never adds more than 5 degrees, never holds longer than 1 second |
| Broken reading, or none for 50 ms | Learning part fades out over 0.3 s, and the drone flies on plain PID. `gusts.csv` saves the reason and the time |
| Learned push is impossibly strong, or at its limit for 2 seconds | Same |

It stays off until the next reset, and the log says why. The 0.30 m landing rule and lost radio belong to the flight code.

**The numbers above are proposals.** They are in `shared/settings.toml`.

## Using it from the flight code

```python
check_ready_to_fly(settings)                       # control/freeze.py, before takeoff
follower = FollowerController(settings, fitted, on_event=save_event)
follower.on_reading(row, now_ms)                   # every reading, names as in samples.csv
follower.on_warning(warning, arrival_ms)           # after the delay queue. None: can't tell
send(follower.command(spot, spot_speed, now_ms))   # the position to send to the drone
follower.reset(now_ms)                             # after each gust's 4 seconds
```

- Measure the 0.30 m limit and log the commanded position from the path's `spot`, not from what `command()` returns. That one is moved on purpose.
- On the drone, `stateEstimate.pitch` has the opposite sign from our logs. Flip it before calling `on_reading`.
- The gust program keeps a `ResetGate`. It says if the drone has had 3 seconds to settle since the reset. The follower never sees it.
- Run `check_drone_pid()` on the ground before every flight.

## Try it (safe, nothing moves)

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m control.pretend_gust --test T5 --gust G-fast
```

## Freezing

After tuning on G-med, `python -m control.freeze v1` writes `frozen/v1.json` with every setting and fitted number. Set `run.purpose = "main"` and `run.frozen_file = "frozen/v1.json"`. A main trial then refuses to start if anything changed, if a number is unknown, or if it was fitted to pretend data. That includes the battery range, the analysis limits and the predicted crossing. It also won't freeze a path the main tests don't use, such as the helix (`paths.main_test_paths`).
