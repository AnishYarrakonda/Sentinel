# estimator: how the scout feels the wind

The scout has no wind sensor. It works out the wind from its own motion.

**How it has been tested:** in simulation only. The drone version compiles for the Crazyflie and gives the same answers as the Python version on a computer. It has never been on a drone.

| File | What it does |
|---|---|
| `wind.py` | Turns readings into a wind speed. Both ways are here. |
| `small_net.py` | A small neural network, written out line by line. |
| `recordings.py` | Reads our logs. Refuses every gust type except G-med. |
| `train.py` | Fits both ways to recorded flights, and a straight line to compare them with. |
| `export_c.py` | Writes the fitted numbers for the drone. |

The same math in C, for the scout, is in `warning/drone_app/src/` (`wind_math.c` and `wind_app.c`), because a drone can hold only one app.

## Two ways to get the wind

**The physics formula.** Air moving past the drone pushes on it. The accelerometer feels that push. The motors' lift points straight out of the drone's top, so anything it feels sideways is the air. More wind means more push:

    push = drag number x motor speed x (wind - the drone's own speed) + small error

Training finds the drag number and the small error. Then we turn the formula around and get the wind.

**The small network.** It gets the last 10 readings (100 ms) of 15 values each, so 150 numbers go in and one wind speed comes out. It has 10,081 numbers that training adjusts. It only ever learns from our wind sensor's readings.

If the network's answer isn't a wind we trained on, the scout uses the physics formula. Every answer says which way it came from and if it can be trusted.

## Training it honestly

- Only G-med flights. The code refuses the others.
- Whole flights are kept together. Two readings 10 ms apart are nearly the same, so splitting them would be like testing with the answer key.
- 20 flights to train, 5 to check, 5 set aside. The program names those last 5 but doesn't score them until you ask with `--final-test`, after the freeze.
- It also shows the error of a plain straight-line fit: one number per input, added up. It sees the same 150 inputs as the network and is checked on the same flights. **If the network can't beat it, we say so.** On other people's indoor flights it did about as well as the network ([benchmarks/public_flights](../benchmarks/public_flights/README.md)). It is only a comparison and never goes on a drone.
- **The scout has to hover beside the wind sensor for these flights.** The sensor stands still. On a path, the scout meets the gust earlier or later than the sensor and learns the wrong answer. In the simulator that made the physics formula almost useless.

## Putting it on the scout (a person does this, not done yet)

1. `python -m estimator.export_c fitted/wind-v1.json`
2. In `warning/drone_app`, run `make CRAZYFLIE_BASE=/path/to/crazyflie-firmware` with release 2026.08. This only makes a file.
3. A person puts it on the drone with the Crazyflie app, props off.
4. Check that the log value `wind.version` matches the fitted file, and that `wind.tookUs` (how long one answer takes, with interruptions) is well under 10,000.

The wind estimate only reads sensors and reports its answer. It never moves anything, and a test checks that. The same app lands the drone if it loses its radio, and that always comes first (see [warning/drone_app/README.md](../warning/drone_app/README.md)).
