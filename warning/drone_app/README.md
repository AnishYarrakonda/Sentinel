# Warning app for the drones

A small program that runs next to the drone's normal software. It passes gust warnings along and writes down when. It never touches the motors.

**Not built with the maker's tools and not on a drone yet.** Our tests run this same C code on a computer, with stand-ins for the maker's parts.

Both drones run the same app. The computer tells the scout's app which route to use.

## Build it

You need the maker's firmware, version 2026.08, and their ARM compiler ([their guide](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/docs/building-and-flashing/build.md)).

```bash
git clone --recursive --branch 2026.08 https://github.com/bitcraze/crazyflie-firmware
cd warning/drone_app
make CRAZYFLIE_BASE=/path/to/crazyflie-firmware
```

## Put it on a drone

Only with a person there, everyone clear and the propellers off. Flashing restarts the drone, and that can twitch the motors. Follow the maker's guide, one drone at a time, so the right one gets it. To undo it, install the normal 2026.08 firmware again from the Crazyflie client.

Then run the route test (see `../README.md`). It says so if a drone doesn't have the app.

## For the wind estimate

If the wind estimate runs on the scout, call `warningSendOwn(warning)` from `src/warning_app.h` once when it feels a gust. The warning is 24 bytes, packed as in `shared/warning.py`, with the drone's own time in milliseconds. The computer turns that into shared time.
