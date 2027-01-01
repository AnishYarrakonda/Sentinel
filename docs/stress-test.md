# Can our analysis be trusted? A stress test on pretend data

> **Everything here is pretend.** Nothing on this page is a result about drones. It only tests our programs.

After about 18 February we can't fly new data to fix a mistake. So we tried to break the data checks and the analysis now.

We did three things:

1. Read the code next to the approved plan, line by line.
2. Made thousands of pretend experiments where we know the true answer, and checked what the analysis said.
3. Broke pretend flights on purpose, and checked that the programs noticed.

Make the tables again (about 15 minutes; `--times 50` is quicker and rougher):

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m sim.stress_analysis all
```

## Does it tell the truth?

The true benefit was 20%, and 0% for the false alarm column. 400 pretend experiments on each line. Good numbers are about 5% false alarms and a range that holds the truth about 95% of the time. With 400 tries, a point or two away is luck.

| Situation | False alarms | Range holds the truth | Usually off by |
|---|---|---|---|
| Normal | 6.5% | 93.5% | 0 points |
| Gusts vary twice as much | 6% | 94% | 0 |
| Flights differ a lot (25%) | 3% | 97% | 0 |
| Drone 30% worse by the end of each battery | 6% | 94% | 0 |
| Drone slowly 40% worse by the last flight | 5% | 95% | 0 |
| **The same slow change, tests not shuffled** | **96%** | **4%** | **9 points too low** |
| 20% of flights in the folder twice | 9.5% | 90.5% | 0 |
| 10% of T1 and T2 labels swapped | 5% | 57% | 4 points too low |
| 10% of warnings lost and nobody noticed | 6.5% | 82.5% | 2 points too low |
| The hardest gusts get thrown out | 6% | 25% | 5 points too low |
| **Gusts always at one lap spot, where warnings help 10 points more** | **98.5%** | **0.5%** | **10 points too high** |
| Looking every 10 blocks and stopping at the first clear effect | 18.5% | | |

What that means:

- **Shuffling the tests inside every flight protects us** from tired batteries and slow changes. Without it the answer is worthless.
- **No statistics can fix gusts that always hit the same lap spot**, if warnings help more there than elsewhere. In the last column "10 points" is simply what we put in. The false alarm column means a warning that does nothing over the whole lap would still look helpful.
- **Never look at results early.** `check` doesn't show them.

## How many gusts are needed?

"Found" means the whole 95% range is above zero, for all three gust types together. 150 pretend experiments on each line, so each number can be off by about 8 points.

If the error of equal gusts varies by 25%:

| Valid gusts per condition | True benefit 5% | 10% | 15% | 20% |
|---|---|---|---|---|
| 20 | 20% | 59% | 92% | 100% |
| 40 | 39% | 86% | 99% | 100% |
| 60 | 45% | 96% | 100% | 100% |
| 80 (the plan) | 53% | 99% | 100% | 100% |

If it varies by 50%:

| Valid gusts per condition | True benefit 5% | 10% | 15% | 20% |
|---|---|---|---|---|
| 20 | 11% | 20% | 41% | 64% |
| 40 | 16% | 39% | 72% | 90% |
| 60 | 16% | 45% | 89% | 97% |
| 80 (the plan) | 19% | 57% | 86% | 99% |

For one gust type alone it is much harder: with 80 gusts, 25% variation and a 10% benefit, 69%. Phase 0's 40 repeat gusts will tell us which table is ours.

**The delay where a warning stops helping** needs a big benefit at 0 ms. With 80 gusts and 25% variation, our answer landed within 150 ms of the truth in 48% of tries if the benefit was 10%, 93% if it was 20%, and 99% if it was 30%. With 50% variation: 11%, 56% and 84%.

**The scout's share of the possible benefit** comes out as a wide range: about plus or minus 12 points at best, and 30 or more when the benefit is 10%.

## How long will it take?

One flight takes 4 minutes and gave 11 good gusts in the pretend sessions. **The thrown-out share and the time between flights are guesses.** Setup, repairs and charging are not in it.

| | Gusts | Good day: 10% thrown out, 11 gusts a flight, 5 minutes between | Middle: 15%, 9, 8 minutes | Bad: 25%, 7, 12 minutes |
|---|---|---|---|---|
| Everything | 2,320 | 35 hours, 235 flights | **61 hours, 304 flights** | 118 hours, 442 flights |
| Without the spacing test | 2,080 | 32 | 54 | 106 |
| And without the 300 and 600 ms reference tests | 1,920 | 29 | 50 | 98 |
| The same, 60 gusts per condition | 1,440 | 22 | 38 | 73 |
| The same, 40 gusts per condition | 960 | 15 | 25 | 49 |
| The same, 20 gusts per condition | 480 | 7 | 13 | 25 |

The rows follow the cutting order in Addendum 1 (the optional tilt test, which isn't in the 2,320, goes first). Each flight uses two batteries, one per drone. At about 15 hours a week, 23 January to 18 February is about 55 hours, for everything the team does.

Addendum 1 allows a lower target only if it is the same for every condition in a comparison and **chosen before those trials begin**.

## What was broken

Each of these would have given a wrong or missing answer without a word. All are fixed, with a test in `tests/test_stress.py` or next to the older tests.

- A Lighthouse dropout that began or ended outside the 4 seconds wasn't seen.
- The flight program and the analysis didn't agree on gaps in the scout's readings, a lost second message or the battery. A gust could count as done in the plan and then get thrown out later, and nobody would fly it again. Now they agree, and `rig.plan redo_all` puts any others back in line.
- A flight copied into the folder twice was counted twice.
- A wrong controller, delay or sender under the right label wasn't noticed.
- Changed battery or analysis limits could slip in after the freeze.
- Runs with another fan pattern, path or warning route could be mixed.
- "A late warning hurts" was called not testable in cases where the data showed harm.
- A condition that lost over 25% of its gusts could still give a final answer.
- A dead wind sensor let a whole session go on, and none of its gusts could count.
- A reference warning that was never sent, and a scout's false alarm before the gust, were silent. Both still count, but are reported.

## What this test can't tell

- Whether the real drones behave like the pretend ones. Gust spread, flight spread and every benefit here are made up.
- Whether the flaps, sensors or radio have a problem nobody thought of.
- Whether the approved measure is the best one. It was taken as given.
