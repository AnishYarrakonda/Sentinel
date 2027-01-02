# Changes that wait for the safety committee

**PLANNED. Nothing here has been flown.** The approved plan, Addendum 1, is still what every program does. On 1 Jan 2027 the team agreed to ask the fair's safety committee (the SRC) for the changes below. The code for them is ready and switched off.

| Change | Addendum 1 | New choice | Name for the switch |
|---|---|---|---|
| The follower's path | The most repeatable of the Phase 0 paths | A straight line across the wind, always 1.50 m behind the scout: `run.path = "across"` | `across` |
| What counts as error | How far the drone is from its moving spot | Only the push in the wind direction, so how far it is off that line: `analysis.deviation = "push"`. The old measure is always shown next to it | `push` |
| When the gust arrives | The front moves as fast as the wind | The front moves at the share Phase 0 measures: `warning.front_speed_share` | `front_speed` |

**The switch.** A real flight, a real Phase 0 recording and real results stop if they use one of these and its name isn't in `src.allowed_changes` in `shared/settings.toml`. Only a person adds a name, after the SRC says yes to that change. Pretend flights can use all three now.

## Once the SRC says yes

1. Put the names it allowed in `src.allowed_changes`, such as `["across", "push", "front_speed"]`.
2. `run.path = "across"`, and `paths.main_test_paths = ["across"]`. Without the second one the settings can't be frozen for the main tests.
3. `run.scout_moves = false`, so the scout hovers. Otherwise it flies the line too, and a real gust session refuses because it comes too close to the wind sensor beside it. Nothing stops a hovering scout today, so a person has to check that the SRC is fine with it.
4. `paths.across_length_m`: as long as the wind map says the wind is even, at most.
5. `analysis.deviation = "push"`.
6. `warning.front_speed_share`: copy it from `phase0_suggested_settings.csv`. It's measured with the wind sensor alone, before any main test.
7. Freeze. After that none of these can change.

If the SRC says no to one of them, leave that one as it is. Each one works without the others, but `push` only makes sense with `across`: on the line toward the fans it also counts the drone's normal lag.

`gust_schedule.flaps_open_at_lap_share` picks where on the lap a gust starts. On `across`, 0 is the turn at the cooler's end and 0.25 is the middle of the line. That choice is still open.

## Try it

```bash
uv run --python 3.12 python -m flight.fly_path --pretend --drones both --path across
```
