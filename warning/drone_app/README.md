# Our app for the drones

A small program that runs next to the drone's normal software. It does three jobs:

- `warning_app.c` passes gust warnings along and writes down when. It never touches the motors.
- `landing.c` lands the drone gently if it stops hearing the computer. It only sends a flying command when the drone is already in the air, so it can't start a motor on the floor. What it does, step by step, is in [flight/README.md](../../flight/README.md).
- `wind_app.c` works out the wind from the drone's own motion, with the math in `wind_math.c`. It only reads sensors. It's left out until there are fitted numbers for it (see below).

**On Drone 1 since 30 Dec 2026 and on Drone 2 since 31 Dec.** It answers on both, but it has never landed a real drone. The wind estimate isn't in it yet. Our tests run this same C code on a computer, with stand-ins for the maker's parts.

Both drones run the same app. The computer tells the scout's app which route to use.

## Build it

You need the maker's firmware, version 2026.08, and their ARM compiler ([their guide](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/docs/building-and-flashing/build.md)).

```bash
git clone --recursive --branch 2026.08 https://github.com/bitcraze/crazyflie-firmware
cd warning/drone_app
make CRAZYFLIE_BASE=/path/to/crazyflie-firmware
```

**Check that our code is really in it.** On one Mac, plain `make` left our app out and still said it worked. This has to print a line:

```bash
arm-none-eabi-nm build/cf2.elf | grep landingStep
```

## Put it on a drone

Only with a person there, everyone clear and the propellers off. Flashing restarts the drone, and that can twitch the motors. Follow the maker's guide, one drone at a time, so the right one gets it. To undo it, install the normal 2026.08 firmware again from the Crazyflie client.

Then run the route test (see `../README.md`). It says so if a drone doesn't have the app.

**Before trusting the landing:** test it on one drone, low, over something soft, with the supervisor there and nobody near. The steps are in [docs/lost-radio-test.md](../../docs/lost-radio-test.md). Do this again after every change to the app.

## The wind estimate

A drone can hold only one app, so the wind estimate is part of this one. To put it in, first fit it to our own flights (see [estimator/README.md](../../estimator/README.md)), then write its numbers and build again:

```bash
python -m estimator.export_c fitted/wind-v1.json
cd warning/drone_app
make CRAZYFLIE_BASE=/path/to/crazyflie-firmware
```

That makes `src/wind_numbers.h`. Without that file, the app builds without the wind estimate.

**The landing always comes first.** The wind estimate has a task of its own, below the task that does the landing. When the landing has something to do, the chip stops working on the wind and does the landing. Keep it that way: don't make the two share anything one of them could wait for.

What fits on the drone, built with 2026.08:

| | Without the wind estimate | With it | The drone has |
|---|---|---|---|
| Storage (flash) | 306,528 bytes | 349,676 bytes | 1,032,192 bytes |
| Main memory (RAM) | 94,624 bytes | 98,032 bytes | 131,072 bytes |
| Small fast memory (CCM) | 64,984 bytes | 64,984 bytes | 65,536 bytes |

Only 552 bytes of the small memory are free, so new code has to keep its memory in the main one, as `wind_app.c` does.

**Not written yet:** the rule on the drone that decides "that was a gust". `warning/gust_watch.py` has it for the pretend drones, and its two limits need Phase 0 flights. When it's written, it calls `warningSendOwn(warning)` from `src/warning_app.h` once when it feels a gust. The warning is 24 bytes, packed as in `shared/warning.py`, with the drone's own time in milliseconds. The computer turns that into shared time.
