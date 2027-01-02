# Side check: our wind sensing on other people's flights

**This is not our experiment.** We didn't fly these drones, and this isn't in our approved plan. It asks whether our software idea holds up on real flights while our own fan tests are paused. Nothing here may be shown as a SENTINEL result.

**Credit.**

- **Indoors:** Neural-Fly, by Michael O'Connell, Guanya Shi, Xichen Shi, Kamyar Azizzadenesheli, Anima Anandkumar, Yisong Yue and Soon-Jo Chung (Caltech), *Science Robotics* 7(66), eabm6597, 2022, [doi:10.1126/scirobotics.abm6597](https://doi.org/10.1126/scirobotics.abm6597), from [github.com/aerorobotics/neural-fly](https://github.com/aerorobotics/neural-fly), commit `0ed5024`. Their terms: "for personal and educational use only", and written permission for anything more. Ask them before using this in a published paper.
- **Outdoors:** Data Collected with Package Delivery Quadcopter Drone, by Thiago A. Rodrigues, Jay Patrikar, Arnav Choudhry, Jacob Feldgoise, Vaibhav Arcot, Aradhana Gahlaut, Sophia Lau, Brady Moon, Bastian Wagner, H. Scott Matthews, Sebastian Scherer and Constantine Samaras (mostly Carnegie Mellon), [doi:10.1184/R1/12683453](https://doi.org/10.1184/R1/12683453), described in [doi:10.1038/s41597-021-00930-x](https://doi.org/10.1038/s41597-021-00930-x). License: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). We picked out the still moments and turned the readings into our units.

Neither set of files is in this repo.

## The answer

A drone can work out the wind from its own motion on real flights. **Whether our small network beats a well-tuned physics formula depends on the data:**

| | Indoors, fan wall | Outdoors, natural wind |
|---|---|---|
| Flights | 41, steady wind, few strengths | 196 on 17 days, changing wind |
| True wind | The fan setting | A wind sensor on the drone |
| What was scored | Wind along one direction | Wind strength, drone not moving sideways |
| Tuned formula's error | 0.64 m/s | 0.81 m/s |
| Network's error | 0.58 m/s | **0.66 m/s** |
| Network minus formula (95% range) | -0.06 (-0.14 to +0.03) | -0.15 (-0.23 to -0.02) |
| **Verdict** | **Too close to call** | **The network wins, on 16 of 17 days**, but we changed this question after one look at the data ([why](#outdoors)) |

One reason could be that the network needs many flights in many winds. We haven't tested that.

## Outdoors

Typical error in the wind's strength, in m/s, on days that were never in training:

| Test | Always guess the average | Formula as planned | Tuned formula | Straight-line fit | Small network |
|---|---|---|---|---|---|
| **Main question: a new day** (17 days) | 1.95 | 1.38 | 0.81 | 1.47 | **0.66** |
| Train on calmer days, test on the 4 windiest | 1.89 | 1.74 | 0.93 | 2.60 | **0.69** |
| Only while hovering level (added after seeing the main result) | 1.99 | 1.35 | 0.80 | 1.70 | **0.58** |

![Errors outdoors, for each day](results-outdoors.png)

- **The network failed on one day.** On 7 April 2019 its error was 1.46 m/s, twice the tuned formula's 0.69. It was the first day of their flights, mostly on routes that other days rarely used. The trouble came while climbing or coming down: hovering level, the two were equal that day (0.62 and 0.64). We don't know the cause, and the day's average readings don't look unusual. So a network can go wrong without warning, and a physics formula to fall back on is worth having.
- **Tuning the formula mattered a lot** (1.38 to 0.81). Comparing the network only with the planned formula would have made it look far better than it is.
- A straight-line fit does badly here, because wind strength has no direction and a straight line can't turn a push from any side into a strength.

**What we changed after a first look.** The first version (`5953974`) also scored the wind's direction, and scored cruising flight too. We ran it once with one repeat, and errors of about 3 m/s looked wrong. Checking the files themselves, we found the wind sensor about half a second late, and its direction swinging by 2 to 5 m/s sideways when the drone turned. No steady compass error explained that. So we corrected the delay, scored only strength and only while the drone isn't moving sideways, and committed the new question (`8a3588c`) before running it. In that first version the gap (-0.17 m/s, range -0.38 to +0.07) was too close to call.

**Limits.** A DJI Matrice 100 is far bigger and heavier than our drones. The files have no motor readings, so battery power stands in. There are about 7 readings a second, so the network's 10 readings cover 1.3 seconds, not 100 ms. In most of the scored moments the drone is climbing or coming down. The network may partly learn the wind sensor's own quirks, which a formula can't.

## Indoors

Typical error in m/s (smaller is better), with 100 ms of readings and five repeats:

| Test | Always guess the average | Formula as planned | Tuned formula | Straight-line fit | Small network |
|---|---|---|---|---|---|
| **Main question: a wind strength never in training** (7 strengths, 1.3 to 8.5 m/s) | 2.28 | 0.78 | 0.64 | **0.53** | 0.58 |
| A new flight, at wind strengths it trained on (6 groups) | 4.10 | 1.05 | 0.64 | 0.56 | **0.35** |
| Train on random paths, test on figure eights (12 flights) | 2.10 | 0.63 | 0.58 | **0.49** | 0.69 |
| A different drone, a wind strength never in training (3 strengths) | 1.10 | 0.42 | **0.33** | 0.43 | 0.39 |

![Errors of the three ways, for each test group](results.png)

- **Main question: too close to call.** The network's error was 0.06 m/s smaller than the tuned formula's, and the 95% range runs from 0.14 smaller to 0.03 larger. It won at 5 of the 7 strengths.
- **A plain straight-line fit did as well as the network** there (0.05 m/s smaller error, range 0.12 smaller to 0.02 larger). So there, what helps is having more inputs, not the network's curves.
- **The network wins clearly only when it has already seen those wind strengths** (0.29 m/s smaller error, range 0.25 to 0.34, all 6 groups). That test has just four strengths, so it could be recognizing them instead of measuring the wind.
- On the other drone the tuned formula did better than the network, but three strengths are too few to be sure.
- 200 ms of readings gave the same picture.

**Swinging wind.** In six flights the fans swung by 2.4 m/s around 8.5. These flights have no exact truth, because the files don't say when the swing starts. We only looked at how big a swing each way reported: planned formula 2.05 m/s, straight line 2.02, tuned formula 1.78, network 1.65. The real air may swing less than the fans, but the network, trained only on steady wind, showed the smallest swing. Our gusts change much faster than this.

## What it means for our own tests (IDEAS, no one has approved them)

1. Score the network on a wind strength that was never in its training. Indoors, a test on new flights at the same strength made it look much better than it was.
2. Our plan trains only on G-med gusts. If a few calibration recordings at other fan strengths are allowed, they would show whether the network learned wind or learned G-med.
3. Tune the formula as hard as the network, and report a straight-line fit too.
4. Keep the physics formula as the fallback. The April day shows why. Our scout's own check (is the answer a wind we trained on?) may not catch that kind of failure.
5. Check the wind sensor's delay before training on it. Half a second would spoil a gust that rises in 0.3 seconds.

## How it was done

- Indoors, the tests, the scores and the main question were committed (`73a3100`) before the first run, and nothing in the methods changed after. Outdoors is described above. The chart gained the straight-line fit later, and the results file was made smaller.
- Whole flights are kept together. Some flights train, others are used to make choices, and the rest are only scored. A test checks that no flight is in two groups and that a left-out wind is never in training.
- The formula was tuned as hard as the network: 19 versions indoors and 36 outdoors (how motor speed counts, a curve in the drag, how many readings to average), with the best picked on the same checking flights.
- The ranges redraw whole groups (a wind strength, a controller or a day), because flights in one group aren't independent. With 3 to 7 groups, as indoors, they are rough.
- Indoors, no wind (0) and the strongest wind (12.1 m/s) are left out of the main score, because nothing in training lies beyond them. Errors there: tuned formula 1.08 and 1.54, straight line 0.71 and 1.78, network 0.55 and 1.34.

## Where the indoor flights differ from our scout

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

# Outdoors: download parameters.csv and flights.zip from doi:10.1184/R1/12683453 and unzip
python -m benchmarks.public_flights.delivery ../delivery-flights   # about 2 minutes

python -m benchmarks.public_flights.chart
```

[DATASETS.md](DATASETS.md) lists the other public flights we looked at and why we didn't use them.

## If anyone wants to show this at the fair

The fair's forms we filed say our data is "self-collected". We found no rule against public data, but we also found none that covers a side check like this. So: keep it out of the abstract and the results, credit the authors, and ask the fair's review committee (SRC) before putting it on the board or using it for a conclusion. AI wrote this code and this page, and the fair's rules want the team's poster and abstract in the team's own words.
