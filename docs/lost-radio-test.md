# Testing the landing on a lost radio

**Not done yet, on either drone.** Everything so far is simulation. People do this test, never Claude. Do all of it on one drone before the other, and again after every change to the app on the drones.

**What we want to know:** if a drone stops hearing the computer, does our app on it really bring it down slowly and stop the motors on the floor?

## Before you start

- Our adult supervisor is in the room. Everyone wears safety glasses.
- The fans are off and unplugged.
- Only the drone being tested is on. Its battery is charged, at least 4.1 V.
- It's allowed to fly: its open rows in the team's task list are done.
- **The drone sits on X 1, and the spot above it is clear.** With its Lighthouse deck on, the program only starts if the drone reads within 0.2 m of X 1, both ways (forward or back, and left or right). Farther away it says `position is off` and doesn't fly. We read this in the code and haven't tried it on a real drone. Without that deck, its start spot counts as zero, but use X 1 anyway.
- Something soft and **flat** covers the floor under it and about 1 m around it, like a thin foam mat. A Flow deck needs a pattern to see, so a plain white sheet is bad.
- Everyone stays at least 2 m away, and nobody reaches for the drone until its propellers have stopped.
- One person types. Another films it with a tape measure or ruler in the picture.

## Part 1: the program goes quiet, the radio stays on

This comes first, because **ENTER twice still cuts the motors**.

```bash
uv run --with cflib python drones/landing_test.py 1     # or 2 for Drone 2
```

The drone restarts, and the propellers may twitch. After `go` it hovers at 0.4 m for about 3 seconds. Then the program stops saying "I'm still here".

| When | What should happen |
|---|---|
| First second | It keeps hovering on its spot |
| Next 2 to 3 seconds | It comes down slowly, at 0.25 m/s |
| On the floor | The motors stop by themselves, and stay locked |
| On the screen | `The app says it landed Drone 1 by itself` |

If it does anything else, press ENTER twice. It drops from 0.4 m or less. If the app doesn't land it within about 7 seconds, the program lands it and says `NOT PASSED`.

Do it 3 times. Turn the drone off and on in between. **Stop here if any of the 3 goes wrong.**

## Part 2: the radio is really gone

Only after Part 1 went right 3 times. **Once the radio is out, nothing can stop the drone, not even ENTER.** So everyone is already clear before `go`.

```bash
uv run --with cflib python drones/landing_test.py 1 unplug
```

Once it hovers, pull the Crazyradio out of the computer. You have 20 seconds. After that it lands normally, and the test doesn't count. It should do the same as in Part 1. The program can't see it, so what you saw and the film are the only record.

## Write down, even if it fails

- Date, which drone, which battery, who was there
- Part 1 or 2, and which try
- Did it stay on its spot? How far from it did it land, in cm?
- Did it come down slowly, and did the motors stop on the floor?
- Anything strange

Part 1 saves `landing_test_readings.csv` and `landing_test_log.txt` in `drones/`. Put them in the team's Drive folder for flight data, not here. In the readings, `landing.doing` is what the app was doing: 1 watching, 3 landing, 4 stopped, 5 locked.

The 1 m, the 2 m and the 3 tries are suggestions by Claude. The supervisor can ask for more.

## Props off: the extra radio messages

**Not done yet.** This is a separate check, for before the first flight with two drones. People do it, never Claude. Nothing flies, and nobody types `go`.

**What we want to know:** with two drones, `fly_both.py` makes each one send 50 more small radio messages a second, with its base station angles. Both drones share one Crazyradio. Does that leave gaps in the radio? Simulation can't tell us.

It needs the start spots first. `fly_both.py` refuses two drones until a person has filled them in and confirmed them.

1. Our adult supervisor is there. **Take all the propellers off both drones.** The program restarts the drones, and the motors may twitch. Keep the fans off and unplugged.
2. Charge both batteries to at least 4.1 V. Put each drone on its own start spot, where both base stations can see it.
3. First, one drone at a time, without the extra messages. Turn on only that drone and put it on X 1:

   ```bash
   uv run --with cflib python drones/landing_test.py 1     # then the same with 2
   ```

   Write down the line `longest radio silence`. When it asks for `go`, type `q`.
4. Then both drones on, each on its own spot, with the extra messages:

   ```bash
   uv run --python 3.12 --with cflib python drones/fly_both.py quick
   ```

   Write down the same line for both drones, and any line with `problem` or `CAREFUL`. When it asks for `go`, type `q`.
5. Do steps 3 and 4 three times each, without moving the computer or the radio.

| What you see in step 4 | What it means |
|---|---|
| About the same silence as in step 3, and no problems | The extra messages don't seem to be a problem on the floor |
| Clearly longer than in step 3 | Write it down, and don't fly two drones until someone has looked at it. It could be the extra messages, or just two drones sharing one radio |
| Close to 0.8 s | Don't fly. In the air, both drones land after 0.8 s without readings |
| `not sending base station readings`, `lost radio signal` or `will not reconnect` | Don't fly. Write down the exact words |

Also write down the date, which batteries, where the computer was and who was there. Put `fly_both_log.txt` and `landing_test_log.txt` from `drones/` in the team's Drive folder for flight data, not here.

A good result only counts for drones sitting still with their motors off. Running motors can disturb a radio too, and this can't show that. The three tries are a suggestion by Claude.
