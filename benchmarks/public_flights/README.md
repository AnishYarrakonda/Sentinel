# Side check: our wind sensing on other people's flights

**This is not our experiment.** We didn't fly these drones, and this isn't in our approved plan. It asks whether our software idea holds up on real flights while our own fan tests are paused. Nothing here may be shown as a SENTINEL result.

**Credit.** The flights are from Neural-Fly, by Michael O'Connell, Guanya Shi, Xichen Shi, Kamyar Azizzadenesheli, Anima Anandkumar, Yisong Yue and Soon-Jo Chung (Caltech), *Science Robotics* 7(66), eabm6597, 2022, [doi:10.1126/scirobotics.abm6597](https://doi.org/10.1126/scirobotics.abm6597), from [github.com/aerorobotics/neural-fly](https://github.com/aerorobotics/neural-fly), commit `0ed5024`. Their terms: "for personal and educational use only", and written permission for anything more. So their files are **not** in this repo. Ask them before using this in a published paper.

## The answer

A drone can work out the wind from its own motion, and both our ways do it on real flights. **The network did not clearly beat a well-tuned physics formula.**

Typical error in m/s (smaller is better), with 100 ms of readings and five repeats:

| Test | Always guess the average | Formula as planned | Tuned formula | Straight-line fit | Small network |
|---|---|---|---|---|---|
| **Main question: a wind strength never in training** (7 strengths, 1.3 to 8.5 m/s) | 2.28 | 0.78 | 0.64 | **0.53** | 0.58 |
| A new flight, at wind strengths it trained on (6 groups) | 4.10 | 1.05 | 0.64 | 0.56 | **0.35** |
| Train on random paths, test on figure eights (12 flights) | 2.10 | 0.63 | 0.58 | **0.49** | 0.69 |
| A different drone, a wind strength never in training (3 strengths) | 1.10 | 0.42 | **0.33** | 0.43 | 0.39 |

![Errors of the three ways, for each test group](results.png)

- **Main question: too close to call.** The network's error was 0.06 m/s smaller than the tuned formula's, and the 95% range runs from 0.14 smaller to 0.03 larger. It won at 5 of the 7 strengths.
- **A plain straight-line fit did as well as the network** there (0.05 m/s smaller error, range 0.12 smaller to 0.02 larger). So what helps is having more inputs, not the network's curves.
- **The network wins clearly only when it has already seen those wind strengths** (0.29 m/s smaller error, range 0.25 to 0.34, all 6 groups). That test has just four strengths, so it could be recognizing them instead of measuring the wind.
- On the other drone the tuned formula did better than the network, but three strengths are too few to be sure.
- 200 ms of readings gave the same picture.

**Swinging wind.** In six flights the fans swung by 2.4 m/s around 8.5. These flights have no exact truth, because the files don't say when the swing starts. We only looked at how big a swing each way reported: planned formula 2.05 m/s, straight line 2.02, tuned formula 1.78, network 1.65. The real air may swing less than the fans, but the network, trained only on steady wind, showed the smallest swing. Our gusts change much faster than this.

## What it means for our own tests (IDEAS, no one has approved them)

1. Score the network on a wind strength that was never in its training. A test on new flights at the same strength can make it look better than it is.
2. Our plan trains only on G-med gusts. If a few calibration recordings at other fan strengths are allowed, they would show whether the network learned wind or learned G-med.
3. Report a straight-line fit next to the network. Without it we can't say that a neural network is what helped.

## How it was done

- The tests, the scores and the main question were committed (`73a3100`) before the first run. Nothing in the methods changed after. The chart gained the straight-line fit later, and the results file was made smaller.
- Whole flights are kept together. Some flights train, others are used to make choices, and the rest are only scored. A test checks that no flight is in two groups and that a left-out wind is never in training.
- The formula was tuned as hard as the network: 18 versions of it (how motor speed counts, a curve in the drag, how many readings to average) plus the planned one, with the best picked on the same checking flights.
- The ranges redraw whole groups (a wind strength or a controller), because flights in one group aren't independent. With 3 to 7 groups they are rough.
- No wind (0) and the strongest wind (12.1 m/s) are left out of the main score, because nothing in training lies beyond them. Errors there: tuned formula 1.08 and 1.54, straight line 0.71 and 1.78, network 0.55 and 1.34.

## Where it differs from our scout

| | Ours | These flights |
|---|---|---|
| Drone | Crazyflie, about 30 to 40 g | Much bigger drones |
| Readings a second | 100 | 50 on the main drone, 100 on the other |
| Network | 10 readings, 10,081 numbers | 100 ms is 5 readings and 5,881 numbers on the main drone. The other drone uses our exact 10,081 |
| Accelerometer | Real | Not in the files. Worked out from how the speed changes, so it is a stand-in |
| True wind | Wind sensor | The fan setting, turned into m/s by the authors. **No wind sensor in the files** |
| Wind | Short gusts | Steady, except six flights |
| Flying | Hovering beside the sensor | Moving along paths |

So these errors say nothing about how well our own scout will do.

## Run it

```
git clone https://github.com/aerorobotics/neural-fly ../neural-fly
python -m benchmarks.public_flights.run ../neural-fly      # about 5 minutes
python -m benchmarks.public_flights.chart
```

[DATASETS.md](DATASETS.md) lists the other public flights we looked at and why we didn't use them.

## If anyone wants to show this at the fair

The fair's forms we filed say our data is "self-collected". We found no rule against public data, but we also found none that covers a side check like this. So: keep it out of the abstract and the results, credit the authors, and ask the fair's review committee (SRC) before putting it on the board or using it for a conclusion. AI wrote this code and this page, and the fair's rules want the team's poster and abstract in the team's own words.
