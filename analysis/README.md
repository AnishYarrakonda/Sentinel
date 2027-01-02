# analysis: from raw logs to answers

Checks the logs, throws out gusts that break the plan's rules, works out how much a warning helps, and draws the charts. We wrote it before any data exists, so nobody can pick a method after seeing which one looks best.

**How it has been tested:** on pretend data only, and in thousands of pretend experiments with things going wrong on purpose: [docs/stress-test.md](../docs/stress-test.md). No real gust has been analyzed, because none has been flown.

## Commands

From the main folder of the repo:

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m analysis.run_all demo
uv run --python 3.12 --with-requirements requirements.txt python -m analysis.run_all check RAW_FOLDER
uv run --python 3.12 --with-requirements requirements.txt python -m analysis.run_all results RAW_FOLDER
```

| Command | When | What it does |
|---|---|---|
| `demo` | Any time | Makes 2,320 pretend gusts plus a pretend Phase 0, then does everything. Takes under a minute |
| `check` | Right after each session | Finds problems and counts valid gusts. **It never shows a result**, so checking can't tempt anyone to stop early |
| `results` | Once all gusts are in | Phase 0 answers, tables, charts and `summary.md`. On real data it refuses until the choices below are approved and every started condition has its 80 gusts |

Output goes in `analysis_out/`, or wherever `--out` says. Raw files are only read. The program refuses to write inside the raw folder, or to mix pretend and real logs.

## What happens to a gust

1. **`logs.py` reads it** and lists problems: missing values, dropped gusts, clocks that don't line up, settings that changed between runs.
2. **`discard.py` decides if it counts.** The rules get a copy of the gust with no test name, controller, warning, delay or gust type in it. A test swaps all the labels and checks that every decision stays the same.
3. **`measures.py` measures the error**: the distance between where the drone was and where it was told to be *at that moment*. Measuring to the nearest point of the path would hide a gust that pushes the drone along its path.
4. **`results.py` compares conditions** and works out error bars.
5. **`charts.py` draws them.** Pretend data gets SIMULATED DATA across every chart.

`phase0.py` does the Phase 0 answers. `pretend_data.py` makes logs with a known answer.

A gust is **valid**, **discarded** (the reason is saved) or **undecided**. Undecided means something a rule needs wasn't logged. It doesn't count until a person looks.

**This matters now:** the plan throws out gusts with too much wind beforehand, and that needs a wind sensor. Without wind readings every gust stays undecided, so none would count.

The checker also remembers a fingerprint of every raw file, so an edited file shows up as long as you use the same `--out`. It names flights that didn't mix conditions, and `results` stops if a frozen setting changed between real runs. It also stops if the target number of gusts was changed after a main test was flown, if the same flight is in the folder twice, or if a condition lost more than 25% of its gusts, because the plan then wants the whole condition flown again.

**Gusts to fly again.** The flight program marks most bad gusts itself. If the analysis throws out one that the gust plan counts as done, `check` writes it in `fly_again.csv` and prints the command that puts it back in line.

Real runs with `run.purpose` set to practice or calibration never count. The checker lists them.

## The main ideas, to explain to a judge

**Benefit.** The average error with no warning, minus the average error with a warning. Above zero means the warning helped.

**Equal weight.** We work out the benefit for fast, slow and lopsided gusts separately, then average the three. A type with more gusts doesn't count more.

**Error bars (bootstrap).** We can't repeat the whole experiment 10,000 times, so the computer pretends to. It draws gusts at random from ours, with repeats allowed, and works out the answer again. The middle 95% of those answers is the error bar. If the whole bar is above zero, luck is an unlikely explanation.

**Percent and cm.** The October plan decides "it helped" on the benefit in cm. Addendum 1's share needs percent. Both are in the summary, next to each other, because they can disagree.

**Gusts from the same flight.** They share a battery and the same drift, so they aren't fully separate evidence. Drawing whole flights instead of single gusts allows for that. In our tests with no real effect:

| How the flights were planned | False alarms, drawing single gusts | False alarms, drawing whole flights |
|---|---|---|
| Every flight mixes the conditions | 1% | 2% |
| Each flight does one condition | **57%** | 6% |

(120 pretend experiments each, 25% spread between flights. It should be about 5%.) So **every flight has to mix the conditions.** If no flight has both sides, the result says so.

**Share of the possible benefit.** The scout's benefit divided by the reference warning's benefit. If the reference has no clear benefit, we don't divide, because the answer would mean nothing.

**When a warning is too old.** We find the delay where the benefit crosses zero. If it never does, we say "no crossing within the tested range" and don't guess past it.

**Second looks.** `second_looks.csv` shows the main answers again with other choices: peak error, whole flights, each battery left out, gusts where the learning part switched itself off left out, and thrown-out gusts put back. A switched-off gust still counts in the main answer, because the plan doesn't throw it out. Gusts with no warning push the drone hardest, so they may be thrown out most often. That could make the scout look less useful than it is. So the number thrown out for tilt in each test stands right under the main result. A gust that ended in a landing because the drone went too far is scored at the landing limit.

## Choices a person has to approve

These are settings in the `[analysis]` group of `shared/settings.toml`. When Anish or Vedhanth agrees, put the name and date in `approved_by`. Where the approved plan names a method, it stays the main one, and any replacement is only shown next to it.

| # | What isn't clear | What the code does now | Setting |
|---|---|---|---|
| 1 | Addendum 1 says "average path deviation" but doesn't define it | Average distance from the commanded spot at that moment, 0 to 4 s, sideways and forward only. The October plan said "horizontal". Height error is reported separately. `push` counts only the part in the wind direction. It waits for the SRC, and whichever isn't the main one is shown next to it | `deviation` |
| 2 | The plan draws single gusts. Whole flights would be fairer | Single gusts are the main answer. Whole flights are shown next to it | `resample_by` |
| 3 | October's crossing uses only two neighboring delays | October's method is the main one. A line through all seven delays is shown next to it | `delay_method` |
| 4 | "A required radio packet is lost" could mean a single reading | One of the two messages of a warning was sent but never arrived, or more than 50 ms without readings from either drone | `max_reading_gap_ms` |
| 5 | A scout that never notices a gust | The gust counts, because a missed warning is part of the answer. The number is reported | none |
| 6 | "The role-randomization procedure fails" was about two followers | It now means the wrong condition was flown | none |
| 7 | Recovery "after the gust" has no start | Counted from the largest error. On a moving path the normal wobble may be over 2 cm, and then it never "recovers" | `recovery_band_m` |
| 8 | Testing three main things at once makes a lucky hit likelier | The plan's test is the main answer. A stricter version (Holm) is shown next to it | `main_comparisons` |
| 9 | Which October tests still apply | The ones that can still be run are listed separately. **The team decides which stay**, not this code | `holm_tests` |
| 10 | Does a warning help the learning controller more than PID? Not in the plan | Shown as an extra | none |
| 11 | How the usable battery range is found | Fits a line that is flat and then bends, and uses the careful end of the bend's error bar | none |

If a choice changes the approved analysis, ask the SRC before using it as the main one.

## Phase 0 run names

| Name | What it is | What we get |
|---|---|---|
| `..._Phase0-map_run01` | Wind sensor only, flaps held open | Wind map for each fan pattern |
| `..._Phase0-travel_run01` | Wind sensor only, gusts | Travel time at each spot, and whether peaks repeat within 10% |
| `..._Phase0-path_run01` | One drone flying laps | Drift by path, fan pattern and speed, and the test wind |
| `..._Phase0-battery_run01` | One drone hovering through gusts, full to empty | The usable battery range |
| `..._Phase0-lean_run01` | One drone on the chosen path, the strongest gusts | The most lean the controller asked for |
| `..._Phase0-spread_run01` | About 40 G-med gusts on the chosen path | How much gusts vary, and the smallest benefit 80 gusts can show |
| `..._Phase0-steps_run01` | One drone hovering in still air, its spot jumps 5 cm and back | The delay from a new command to a new lean |
| `..._Phase0-brace_run01` | G-med gusts, the warning lean raised in small steps | The error at each warning lean, and whether the best one beats no lean by more than luck |
| `..._Phase0-scout_run01` | The scout alone on its path, beside the wind sensor | How far the scout's wind estimate is from the sensor, in size and in time |

Only laps that are alike count for drift: not the first or last one in still air, and none before the wind is steady. The repeat gusts can be read before Phase 0 has given the battery range and the wind limit. The checker then says those rules weren't checked. Main tests still stop without them.

`phase0_suggested_settings.csv` lists numbers to copy into `settings.toml`. A person checks them first. Each gust type gets its own travel time, because the flaps stay open for different times and the wind may rise differently.

One of them is `warning.front_speed_share`: how fast the front of a gust moves from the scout spot to the follower spot, divided by the peak wind at the scout spot. It's the average of the gust types, because the scout can't know which type hit it, and the table shows each one. If they differ a lot, one number can't be right for all of them. It also assumes that the scout reports the full strength of the gust. If the scout warns while the wind is still growing, its number is too low and the follower expects the gust too late.

### The three controller recordings

`controller_recordings.py` reads them. It only makes tables and lines in the summary. **It never picks a setting.** How each answer is worked out is proposed (TD125), and nobody has approved it yet.

**5 cm steps** (`phase0_steps.csv`, one row per step). Zero is when the new spot went to the radio. We note when half of the change in the *commanded* lean is done, and when half of the change in the *real* lean is done. Half way is the same rule as for a gust's arrival, because the very first movement is hidden in noise. The readings come 10 ms apart and the two clocks can be a few ms off (the table says how much), so don't read single milliseconds from it.

**Warning lean** (`phase0_brace.csv`, one row per lean, and `phase0_brace_best.csv`). The same average error as in the main tests, for each lean. Gusts go through the same rules for throwing out as the 40 repeat gusts. The table says how many were tried and how many counted, because a lean that gets more gusts thrown out could look better than it is.

- *Is it luck?* The computer mixes up which gust had which lean 2,000 times and counts how often the best lean looks as good as the real one. That allows for picking the best of several. It only compares with no lean. It doesn't say that 3 degrees beats 2 or 4, so look at the whole table.
- The leans are never shuffled, for safety. So the battery, or anything else that changes with time, could look like an effect of the lean. The table has the battery voltage.
- Flights with another `--early` time get their own rows.
- `lean_deg_per_m_s` is the lean in the unit of the setting `warning_response.lean_deg_per_m_s`. A person decides.

**Moving scout** (`phase0_scout_wind.csv`, one row per gust). The sensor stands still and the scout moves, so a gust reaches them at different moments. `error_m_s` is the plain difference at the same moments. `estimate_later_by_ms` is how much later the scout feels the gust, and `scout_downwind_of_sensor_m` how far downwind it was then. `error_lined_up_m_s` takes that time away, so what is left is the error of the estimate itself. `always_guessing_the_average_m_s` is what you'd get without any estimate, so a useful estimate has to beat it. Noise lifts the highest reading a little, so a few percent in `peak_off_percent` can be noise.

It uses the estimate the scout logged. If the wind app was off, it says so and gives no answer. **In pretend runs the estimate is the true wind plus noise, so they say nothing about how good the real one is.**

**How the test wind is picked.** It is the slowest fan speed, with every fan on, that passes all of these:

| Rule | Setting | State |
|---|---|---|
| The scout spot gets at least 2 m/s | `wind.scout_spot_at_least_m_s` | The number is in the plan. Using it here is proposed |
| The wind adds at least 2 cm of drift | `analysis.drift_at_least_m` | Proposed |
| The added drift is at least 3 times the lap-to-lap spread in still air | `analysis.drift_large_times_spread` | Proposed |
| In wind, laps differ by at most 25% of the average drift | `analysis.drift_max_spread_share` | Proposed |
| No safety stop and no tilt limit | `[limits]` | Plan and proposed |
| The path is a line, circle or ellipse, not the helix | `paths.main_test_paths` | Decided 29 Dec (TD90) |

The best path is the one whose drift repeats best at that speed. The summary also says why each slower speed was left out. If the wind at the scout spot wasn't measured at a speed where a path passed, it picks nothing and asks for that measurement, because a guess could pick the wrong speed.

## What it can't do

- It can't see a short Lighthouse dropout by itself, because the drone keeps guessing its position. The flight program has to log `tracking_lost` and `tracking_back`.
- Wind direction isn't in the logs. The team photographs threads for that.
- If a whole condition gets reflown, a person has to move the old runs out of the folder. The program doesn't know which ones to ignore.
- Error bars from fewer than 20 flights are rough, and the results say so.
