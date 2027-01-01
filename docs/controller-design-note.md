# Design note: controllers and wind estimate

28 Dec 2026. Written by Claude for the team, for internal use. PLANNED unless it says otherwise. Nothing here has flown.

## What the paper does, and what we do

The paper is Lamb et al., arXiv [2310.09502](https://arxiv.org/abs/2310.09502). We read it for this note.

| | The paper | Ours |
|---|---|---|
| Flies on top of | PID | PID, the drone's standard one. **Same idea** |
| Network | 3 tiny layers (3, 4 and 8 wide), then an output layer | **Same sizes**, plus one constant input to the output layer |
| Learns during flight | The output layer all the time. The inner layers in small batches | The output layer only. The inner layers are trained once and frozen. **Simpler** |
| What it corrects | Turning force for roll and pitch | Sideways push, by leaning. **Simpler**, because the computer can only send the drone positions |
| What it learns from | How far the drone is from its target | How wrong its own speed prediction was. **Changed**, see below |
| Computer | A small PC on a bigger custom drone | The laptop, over radio |
| Limits, turning itself off, reset before each gust | Not described | **Added** |
| Warning from another drone | None | **Added.** This is our question |

**This is a real difference from the paper, so say so.** The paper's controller learns from how far the drone is from its target. Ours learns from how wrong its own speed prediction was. We can't say we used the paper's learning rule.

**Why?** When a warning comes, the drone leans on purpose and drifts a little. A controller that learns from drift would take that for wind and fight the warning. Ours knows about the lean, so it only learns from what the lean doesn't explain.

**A sign to watch.** Read as written, the paper's error (wanted minus actual) in its control equation makes the error grow. It works with actual minus wanted. We worked out our own signs, and tests check that a steady push gets cancelled.

**Say this plainly to a judge:** ours is a small controller based on the paper's idea, not a copy of their system. For a steady push it acts a lot like a fast, limited version of PID's "I" part.

## Where each piece runs

| Piece | Where | Why |
|---|---|---|
| PID | On the drone | It's already there |
| Learning part and warning response | The computer | It already sends the drone's positions. No new drone code to crash. Costs a radio delay, not measured yet. If it's too slow, both are short enough to move to the drone |
| Wind estimate | **The scout**, in C | The approved plan says so. Moving it to the computer **may need SRC approval** |

The plan doesn't say where the learning controller runs. Anish's Claude agreed to the computer on 28 Dec 2026. Phase 0 has to measure the delay (recording 3).

**How a lean gets in.** The standard PID listens only to positions. Moving the commanded position by 1 cm makes it lean 0.5 degrees more. We ran Bitcraze's own C file next to our copy of its math for 3,000 random steps, and they agreed to 0.00001 degrees.

## Does it fit on the drone?

Built with release 2026.08 and pretend numbers. DONE as a build, not on a drone.

| | Standard firmware | With our wind estimate |
|---|---|---|
| Storage | 304 KB of 1,032 KB | 347 KB |
| Working memory | 92.7 KB of 131 KB | 96.0 KB |

- **Processor time: unknown.** Each answer takes about 10,000 multiplications, 100 times a second. The app times itself (`wind.tookUs`).
- **Radio:** running it on the computer instead would mean sending 15 readings 100 times a second just for this. On the scout, only the answer needs sending.

## Things we found that affect the flights

1. **The standard PID flies behind a moving target.** It ignores path speed, so at 0.3 m/s it trails by about 15 cm. That equals the plan's 0.15 m "skip this gust" limit. Our code aims 15 cm ahead to cancel it, the same for every test. Phase 0 still-air flights need the same aim-ahead, or a slower path. Otherwise the lag looks like drift.
2. **A path with sharp corners upsets every controller.** The simulator's line turns around instantly. The real path should slow down first.
3. **Wind training needs a hovering scout.** See `estimator/README.md`. How good the estimate is on a moving scout is then **unknown** and needs its own check.
4. **If the warning goes drone to drone,** the follower has to work out its lean on board, and that code isn't written. Through the computer, it works as is.

5. **A very late warning adds little or nothing.** Once the gust should be over, the response is zero. So a late warning may lose its benefit without doing harm. Keep that in mind when reading the delay test.

## Recordings we need from Phase 0

Every one needs all columns of `samples.csv` at 100 a second, including turn rates, acceleration and motors. None exist yet.

| # | Recording | What it sets |
|---|---|---|
| 1 | Follower on PID, all four paths, still air, then fans on with flaps shut | Starting numbers. How much wobble to ignore |
| 2 | Follower on PID, about 40 G-med gusts on the chosen path (already on the Phase 0 page) | The network's inner layers, learning speed, forgetting speed |
| 3 | Follower in still air, commanded position moved by 5 cm and back, 10 times | The real delay from command to lean |
| 4 | Follower on G-med, warning lean raised in small steps from 0 | Lean for each m/s, and how early to start |
| 5 | **Scout hovering beside the wind sensor**, 30 G-med flights (20, 5 and 5) | Both wind estimates |
| 6 | Scout on its path, G-med, sensor in place | If the estimate still works while moving, and the warning threshold |
| 7 | After the freeze: 5 flights each of G-fast, G-slow and G-asym | How well the wind estimate carries over. Never for tuning |

Also from Phase 0, with no extra flights: how often readings are more than 50 ms apart, from the times in `samples.csv`. Each long gap turns the learning part off for the rest of that gust, so T4 to T6 would be partly plain PID. Check this before the freeze.

Also from Phase 0: how long the drone takes to settle after a gust. We assume 3 seconds is enough.

**Programs, tested in simulation only:** 3 is `flight.fly_path --phase0 steps`, 4 is `flight.phase0 brace` and 6 is `flight.phase0 scout`. See `flight/README.md`.

## What each gust's row says about the learning part

- **If it switched off**, why and when: `learning_off_reason` and `learning_off_shared_us`. Then we can count how often T4 to T6 fell back to plain PID.
- **How far the learned numbers had moved from their saved start when the flap switch closed:** `learned_moved_at_gust`. They reset after every gust but keep learning during the 8 to 14 s wait. So a gust starts near the saved state, not exactly on it.

We save the movement instead of holding the numbers still. Holding them would need code that decides when a gust has started, which is a new part of the controller that the approved plan doesn't have. **For a person to decide:** how much movement is too much, before the main tests.

## Numbers that are still unknown

`learning.learn_rate`, `speed_pull`, `ignore_below_m_s`, `forget_per_s`, `warning_response.lean_deg_per_m_s`, `start_early_ms`. A real run stops until they are measured. The limits (5 degrees each) are proposed.

## Before the main trials

- [ ] The learning controller beats PID on G-med with no warning. The October plan asked for 25% less peak error, but for a different controller, so the team has to choose the number. Choose it after recording 2 shows how much gusts differ from each other, write it down before any main test, and don't change it after.
- [ ] Compare it with a PID whose "I" part is turned up. If that does just as well, say so.
- [ ] Freeze everything, then don't touch it.
