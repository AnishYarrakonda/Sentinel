# The trust model, in plain words

**Simulation only. Every number on this page is a PLACEHOLDER.** They come from guessed wind and guessed drone motion. They show that the code works. They are not results, so don't put them on the board or in the notebook as findings.

The approved plan allows this model (section 29, and section 6.1 of the machine learning addendum) as a side study. It never flies in the main tests. The plan trains it after the main experiment, on measured values. This is the pipeline, built early.

## The question

The scout says "a gust of 2 m/s is coming". The follower leans into the wind before it arrives. **How hard should it lean?**

- Lean too little, and the gust still pushes it away.
- Lean too much, and it pushes itself off its spot, toward the fans.

**Trust** is one number that sets this. 0 means "ignore the warning", 1 means "lean the normal amount", 2 means "lean twice as much". The lean can never go over 5 degrees, whatever the trust.

The main experiment uses one trust for every warning: the **fixed trust gain**. The model picks a new trust for each warning. Does that help?

## What goes in, what comes out

| In (what the follower knows when the warning arrives) | Example |
|---|---|
| Time left until the gust should hit | 180 ms |
| How strong the warning says it is | 1.9 m/s |
| How far the follower is from the scout | 1.50 m |

Out comes one number: the trust.

## Drawing it on a whiteboard

```
time left ----\      6 middle boxes
strength  -----> [ ][ ][ ][ ][ ][ ] ----> trust, 0 to 2
distance  ----/
```

1. **Scale the inputs**, so that 0 means "average" and 1 means "a bit above average". Otherwise 180 ms would drown out 1.9 m/s.
2. **Each middle box** multiplies every input by its own number (a weight), adds them up, adds one more number (a bias), and squashes the sum to between -1 and 1 (a curve called tanh).
3. **The output box** does the same with the 6 boxes, but squashes to between 0 and 1. Times 2, that's the trust.

Count the numbers: 3 x 6 weights + 6 biases + 6 weights + 1 bias = **31**. That's the whole model.

## How it learns

1. Make a pretend gust with a random wind, length, distance and delay.
2. Fly **nine followers in the same gust**, with trust 0, 0.25, 0.5, up to 2. They feel the same wind, hear the same warning and have the same noise. So any difference comes from the trust.
3. Now we know how far off the spot each trust would have left the drone.
4. Show the network the inputs. If a slightly higher trust would have meant a smaller error, nudge the 31 numbers so that it answers a bit higher. If not, a bit lower.
5. Repeat for hundreds of gusts, over and over.

Nobody tells it the right answer. It only finds out which direction would have been better.

**Three separate sets of gusts.** It learns from the training set. The validation set says when to stop, so it doesn't just memorize. The test set is only for the score. Nothing may be picked or changed because of it. It's like homework, a practice test and the real test.

## What we compare it with

| | What it is |
|---|---|
| No warning | Trust 0 |
| Fixed, as in the plan | One trust, tuned on G-med gusts only, like the real one |
| Fixed, best on training | One trust, tuned on the same gusts as the network. A fairer and harder opponent |
| If-then rule | One sentence with one limit. If this does as well, we don't need a network |
| Perfect hindsight | The best of the nine for every gust. Nobody can do this. It shows how much there is to win |

## What it does today (placeholder)

Average distance from the spot on 400 test gusts. Lower is better.

| | cm |
|---|---|
| No warning | 1.89 |
| Fixed, as in the plan (0.75) | 1.27 |
| Fixed, best on training (1.00) | 1.22 |
| If-then rule | 1.22 |
| **Learned** | **1.22** |
| Perfect hindsight | 1.12 |

- **It beats the plan's fixed gain by 4.0%** (95% range 2.8 to 5.2), because of long gusts. On the short gust (G-fast) it does 30% worse than that gain, about the same as no warning.
- **It doesn't beat a better-tuned fixed trust, or the if-then rule.** No clear difference. Look at the picture: for every warning it picks a trust close to 1. It learned that one good number is almost enough.
- **The warning leaves out how long the gust will last**, because the scout can't know that while it's still blowing. A second network that was also told the length beat the best fixed trust by 3.3% (2.4 to 4.4).

So in the simulation, tuning the fixed trust on more than one kind of gust matters more than using a network.

## Why these numbers changed on 31 Dec

The warning comes in two messages: "a gust is coming", and later "it lasted this long". On a long gust the second one arrives after the gust has reached the follower. The flight code used to ignore it, so the lean stopped while the gust was still blowing. Now the code obeys it. With the old rule the plan's fixed gain left 1.45 cm and the learned model 1.35 cm, on the same gusts.

**Does the new rule always help? No.** On this page both drones hover, and there it helps. In the warning map (`sim/warning_map.py`) the drones fly a path, and there it hurt in about 3 of 4 sets of guesses. We flew the map's 100 sets of guesses again, with the 0.8 s gust, to find out why:

| The same 100 sets of guesses | Error the warning removes, old rule | New rule | New rule better in |
|---|---|---|---|
| Hovering | 23% | 33% | 77 of 100 |
| On the line, flaps open at the start of a lap (as set today) | 17% | 14% | 26 of 100 |
| On the line, flaps open a quarter lap later | 17% | 9% | 35 of 100 |
| On the line, half a lap later | 7% | 19% | 100 of 100 |
| On the line, three quarters of a lap later | 19% | 29% | 97 of 100 |

(The percentages are middle values.)

**It depends on where on its path the follower is when the gust hits.** A drone trails a few centimeters behind its moving spot, even in calm air. The warning's lean pushes it toward the fans. If it's already trailing on that side, more lean makes it worse. If it's trailing on the other side, the lean hides the trailing and looks like a bigger help. Hovering has no trailing, so there we see mostly the gust.

This matters for the real tests too: if the flaps always open at the same spot of the path, that spot can change how good a warning looks.

These answers could flip with measured values. Run it again and report what it says, win or lose.

## Run it again with real values

1. Put each measured low and high in `sim/trust_ranges.toml`, and change `"GUESS"` to `"measured"`. Each entry says how to measure it.
2. Put the other measured numbers in `shared/settings.toml`, above all `warning_response.lean_deg_per_m_s` and `start_early_ms`.
3. Run it. It takes about 3 minutes.

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m sim.trust
```

It saves the model, a report, every test gust and a picture in `sim_runs/trust/`. It prints PLACEHOLDER until no range is a guess.

Change nothing else after looking at the test score. If the model gets changed, give the test set new seeds (`FIRST_SEED` in `sim/trust.py`), because otherwise the real test has become a practice test.

## What is too simple

- Both drones hover. On the simulator's own simple paths the follower is 4 to 6 cm off in calm air, which hides the gust. One check at the end does fly the line.
- It flies the standard PID with the scout's warning (test T2). The learning controller isn't included.
- There are no false alarms. We don't know how often the real scout will give one.
- The pretend wind and drone are simple. `sim/README.md` lists what is left out.

## Questions a judge may ask

**Why not a bigger network?** There are only three inputs, and we wanted to be able to explain it. When we gave it one more piece of information it improved a little, so what it knows matters too. We haven't tried a bigger one.

**How do you know it didn't memorize?** The test gusts come from different random seeds than the training gusts. A test in the code checks that no gust is in two sets.

**Did it beat your simple version?** Say what the latest run says, with the 95% range. With placeholder values: not against a well-tuned fixed trust.

**Why isn't it on the drone?** The approved plan keeps the trust fixed in the main tests, so only one thing changes at a time.

**Who wrote the code?** AI did, and `docs/ai-code-log.md` says so. Be ready to explain every step on this page without it.
