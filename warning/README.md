# Warnings

This carries the "a gust is coming" message to the follower, by either of two routes, and works out when the gust will arrive.

**Tested in simulation only. The app for the drones is written, but it hasn't been built with the drone maker's tools or put on a drone.**

## The two routes

Pick one with `run.warning_route` in `shared/settings.toml`.

| | `computer` | `drone_to_drone` |
|---|---|---|
| Scout's warning | scout, computer, follower | scout, follower |
| Reference warning | computer, follower | computer, scout, follower |
| If a message is lost | The radio sends it again | It's gone. Nobody sends it again |

Both kinds of warning end on the same last link and wait in the same delay queue (0 to 600 ms, in steps of 100). One kind would still have one less hop to travel, so that one is held back by one hop (`warning.radio_hop_ms`). That way neither kind arrives fresher just because of its route.

Both routes need the app in `drone_app/`, because it writes down when each message was sent and received. The same app also lands a drone that lost its radio (see its README).

`drone_to_drone` only makes sense if the scout works out the wind by itself, on board. If the computer does it, the reading has already gone through the computer.

## Choosing a route

Turn on both drones, leave them on the floor, and run:

```bash
uv run --python 3.12 python -m warning.route_test --pretend   # safe, no radio
uv run --with cflib python -m warning.route_test              # both drones on, motors stay off
```

It takes under 2 minutes. It sends 200 test messages by each route, taking turns, and prints the middle time, the jitter, the worst time and how many got lost. The approved limits are a middle time under 25 ms and jitter under 10 ms. The plan doesn't say how to work out jitter. Here it's how much longer than the middle time the slowest 5% take (proposed).

At the end it says which route it would pick and the lines to put in the settings. A person decides. **The numbers from `--pretend` are made up.**

## When will the gust arrive?

`arrival.py`: time left = distance still to go along the wind / wind speed. It's worked out again from where the follower is when the added delay is over. The follower must not brace if:

- the wind speed is missing, broken or under 0.3 m/s
- the follower's position is broken, or it is upwind of where the gust was felt
- the gust already passed

Leaning at the wrong moment could be worse than not leaning at all.

**The front of a gust may be slower than the wind in it.** Addendum 1 uses the wind speed for both. `warning.front_speed_share` corrects the scout's warning: with 0.6, a gust of 2 m/s is expected to travel at 1.2 m/s. Phase 0 measures the share, and the analysis suggests the number. It is 1.0 now, which changes nothing, and a real flight refuses any other value until the SRC allows it. The reference warning isn't corrected, because its speed already comes from a measured travel time.

## Files

| File | What it does |
|---|---|
| `routes.py` | Sends each kind of warning the right way |
| `gust_watch.py` | How the scout decides that a gust hit it. Python only so far, used by the pretend scout |
| `arrival.py` | The arrival time, and when not to trust it |
| `route_test.py` | The test that compares the routes |
| `packets.py` | The small messages between the computer and the app |
| `drone_app/` | The C code for the drones, with its own README |
| `pretend_app.py` | A pretend copy of that app. A test runs both and checks they answer the same |

## Pages used (Crazyflie firmware 2026.08)

- [Drone to drone messages](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/docs/functional-areas/p2p_api.md) and [the maker's example](https://github.com/bitcraze/crazyflie-firmware/tree/2026.08/examples/app_peer_to_peer)
- [Putting our own app on a drone](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/docs/userguides/app_layer.md)
- [Messages between the app and the computer](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/src/modules/src/app_channel.c)
- [The drone's radio code](https://github.com/bitcraze/crazyflie-firmware/blob/2026.08/src/hal/src/radiolink.c)
