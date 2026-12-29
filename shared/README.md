# shared: the parts every program uses

Settings, coordinates, clocks, the warning message and the log files. Other folders import these, so everyone uses the same numbers and names.

**How it has been tested:** in simulation only. Not on the bench, not in flight.

| File | What it does |
|---|---|
| `settings.toml` | Every number, with its unit and where it came from. Change numbers here, never in the code. |
| `settings.py` | Hands out one setting at a time. |
| `coordinates.py` | Where zero is, and how to get the distance from the flaps. |
| `clocks.py` | Lines up the clocks of the Arduino, the drones and the computer. |
| `warning.py` | The warning message, the delay queue and the arrival time. |
| `gust_log.py` | Writes the log files. The column names are at the top. |

## Settings

```python
from shared.settings import load
settings = load()
settings.get('limits.land_if_off_spot_m')   # 0.3
```

If a value says `unknown`, `get()` stops the program and says how to find it. `check_run()` also stops before the run starts if its battery labels, or the numbers its kind of warning needs, are unknown. That way nobody flies on a guess. When someone measures it, put the number in `settings.toml` and change the note next to it.

The `[run]` group at the top is what changes from run to run: the test (T1 to T6), gust, path, spacing, added delay, warning route, and which drone is the scout.

Notes marked `proposed` are suggestions that no person has approved.

## Coordinates (proposed)

Zero is on the floor under the scout spot. x points downwind, z up, y toward the cooler side. The scout spot is 0.75 m from the flaps, so **distance from the flaps = x + 0.75 m**.

| Spot | x | y | z |
|---|---|---|---|
| Flaps | -0.75 | | |
| Scout | 0 | 0 | 0.90 |
| Follower, main | 1.50 | 0 | 1.20 |
| Follower, near | 0.75 | 0 | 1.20 |

## Clocks

Each device counts time from when it turned on, so their times don't match. The computer asks a device for its time and notes when it asked and when the answer came. We assume the device answered halfway between. If the trip took 4 ms, that guess is off by 2 ms at most.

Some clocks also run a little fast or slow. Two checks, some seconds apart, show how much. So check at least twice before a gust and once after it. Don't check right before a gust: the extra radio messages could tip off the follower.

If a device restarts between two checks, its clock starts over. The next check stops and says so.

"Shared time" is the computer's time since the session started.

## The warning message

24 bytes. The computer can only send a drone 30 bytes at once, and drone to drone allows 60, so the same message fits both routes.

| Field | Meaning |
|---|---|
| `gust_number` | Counts warnings in this run |
| `hit_time_ms` | When the gust hit, in shared time |
| `sent_time_ms` | When the message was sent, in shared time |
| `strength_m_s` | How strong the gust is |
| `travel_speed_m_s` | How fast it moves downwind |
| `x_m`, `y_m`, `z_m` | Where it was felt |
| `duration_ms` | How long it lasted, or `None` if it's still blowing |
| `is_update` | True for the second message about the same gust |

**Why two messages?** We want to warn while the gust is still blowing, and then nobody knows yet how long it will last. The first message goes out right away. The second adds the duration.

**Why is the reference warning fair?** It is the same message through the same delay queue, and the message doesn't say which kind it is. For the reference, "where" is the flaps, "when" is the flap switch, and the speed is the distance divided by the measured travel time. So the follower uses one formula for both:

    arrival = hit time + distance still to go / travel speed

**Equally fresh?** One kind of warning makes one radio trip less than the other. `hold_before_sending_ms()` says how long that one has to wait first.

## Log files

One folder per run, such as `2027-01-02_T5_run01`. It refuses to write into a folder that exists, so raw data can't be overwritten. Raw logs go in the team's Drive, not in this repo.

A gust that doesn't count needs a reason from the list in `gust_log.py`, so nobody can make one up after seeing the result.
