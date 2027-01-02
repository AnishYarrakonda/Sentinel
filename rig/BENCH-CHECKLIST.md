# Bench checklist: fans and flaps

Do it in this order. Stop at the first step that doesn't work, and write down what you saw. Nothing here is a measurement for our results.

**Before you start**

- [ ] Our Designated Supervisor is here. Everyone has **safety glasses on**. Hair and sleeves are tied back.
- [ ] **FAN POWER OFF. SERVO POWER OFF.** One person stays at the switch.
- [ ] You have the newest code from `main`.

**What is allowed right now (28 Dec 2026).** We asked the SRC about the fan power supply, the missing column fuses and the servo's power board. They haven't answered.

| | |
|---|---|
| Parts 1, 4 and 6 | OK. No fan and no servo has power |
| Part 5: **one fan at a time** | OK with our Designated Supervisor there. The rear mesh isn't on, so keep hands, hair and sleeves away from both sides |
| Parts 2 and 3: **the servo** | **WAIT for the SRC's answer** |
| The whole fan wall | **WAIT for the SRC's answer** and the rear mesh |

Commands start with `uv run --python 3.12 --with pyserial python -m`. Below it says only the last part, such as `rig.bench console`.

## Part 1: the Arduino, all power off

1. - [ ] Upload `firmware/rig_controller` (version 1.3). The steps are in its README. It replaces every older version.
2. - [ ] Open the Serial Monitor at 115200, Newline. It says `INFO,SENTINEL rig_controller v1.3 ready`. **SAFETY GLASSES ON, THEN PHOTO: THE SCREEN.**
3. - [ ] Type `t` twice. The second number is bigger.
4. - [ ] Type `f 30` and wait. After 1 second it says `FAULT,QUIET`. That is right: it stops by itself when nobody talks to it.
5. - [ ] Close the Serial Monitor. Only one program can use the port. Run `rig.bench console`, type `off`, then `go`, then `s`.

## Part 2: the servo, NO belts. WAIT FOR THE SRC

6. - [ ] Set the servo's power board to 6 V with the multimeter **before** you connect the servo. **SAFETY GLASSES ON, THEN PHOTO: THE METER.**
7. - [ ] Connect the servo. Nothing is on its wheel. Turn the servo power on.
8. - [ ] In the console type `o`. The servo turns, and half a second later it turns back and the screen says `FAULT,SWITCH_TIMEOUT`. That is right: no flap has pressed the switch. **SAFETY GLASSES ON, THEN VIDEO: THE SERVO TURNING.**
9. - [ ] Find the closed and open angles. The program has 40 and 75, and both are guesses. Change `SERVO_CLOSED_DEG` and `SERVO_OPEN_DEG` by 5 at a time, upload, and look again. Put the same two numbers in `shared/settings.toml` (`servo_closed_deg`, `servo_open_deg`).
10. - [ ] Type `o` and press the flap switch by hand within half a second. It says `EVT,SWITCH`. Type `c`.
11. - [ ] Type `o` and don't press it. It says `FAULT,SWITCH_TIMEOUT` and closes.

## Part 3: flaps and belts on, fan power still OFF. WAIT FOR THE SRC

12. - [ ] Servo power off. Put the belts and flaps on. Turn the flaps by hand first: nothing rubs. **SAFETY GLASSES ON, THEN PHOTO: BELTS AND FLAPS FROM BOTH SIDES.**
13. - [ ] Hands away, and keep them away while the servo power is on. **The flaps close by themselves** when the program goes quiet for 1 second, and half a second after opening if the switch isn't pressed. For any work by hand, turn the servo power off first. Servo power on. Type `o`. All 9 flaps are fully open and the switch clicks. Type `c`. No gaps. If the servo hums or pushes against something, press ENTER, servo power off, and change the angle.
14. - [ ] Type `g 300` ten times. Write down each opening time. The plan allows **100 ms at most**. **SAFETY GLASSES ON, THEN VIDEO: FLAPS AND SCREEN TOGETHER.**
15. - [ ] Type `g 120` ten times. None may say that the switch never closed.
16. - [ ] Type `g 800` and press ENTER while the flaps are open. They close right away.
17. - [ ] Type `o`, then close the Terminal window. The flaps close by themselves, at most 1 second later.

## Part 4: the Picos, fan power OFF

18. - [ ] Put the program and `board_number.txt` on each Pico. See `firmware/fan_pico/README.md`.
19. - [ ] Look at the level shifters and write down what is printed on them. **SAFETY GLASSES ON, THEN PHOTO: BOTH SIDES, CLOSE UP.**
20. - [ ] Wire one shifter channel for R1C1, with no fan on it. Turn on only the 5 V.
21. - [ ] Multimeter between the high side and GND. With `f R1C1 0` it shows about 0 V. With `f R1C1 50` about 2.5 V. If it is the wrong way around, set `INVERTED = True` in `main.py`.
22. - [ ] Pull the Pico's USB cable and measure again. **About 5 V means: with an unplugged Pico, the fan goes to full speed.** About 0 V means it stops. Write it down.
23. - [ ] Plug it in and watch the meter while it starts. Does it jump to 5 V for a moment? Write it down.

## Part 5: ONE fan. Supervisor there, glasses on, hands clear

24. - [ ] Only one fan is connected, with a finger guard. Its speed wire is not chained to another fan. Everything else is off the supply.
25. - [ ] Boards on first. Run `rig.bench one-fan R1C1` and follow the screen. Fan power on right before you type `go`. **SAFETY GLASSES ON, THEN VIDEO: FROM FAN POWER ON UNTIL IT STOPS.**
26. - [ ] Put the answer in `shared/settings.toml` (`stops_at_zero`).
27. - [ ] In `rig.bench console`, type `f R1C1 50`. Time how long the sound keeps changing. Do it 3 times, from 0 up and from 50 down. Put the longest time, rounded up, in `settle_s`.
28. - [ ] Type `f R1C1 30`, then pull the Pico's cable. What does the fan do? **Turn the fan power off.** Write it down.
29. - [ ] Fan power off first, then the boards.

## Part 6: the wind sensor, fan and servo power OFF

Only once we have one. This part doesn't need parts 2 to 5. The wiring is in [the rig README](README.md#the-wind-sensor) and nobody has tried it.

30. - [ ] Everything unplugged. Wire the sensor: GND, OUT to A0, TMP to A1, and its own 12 V adapter. **12 V on A0 or A1 breaks the Arduino**, so a second person checks every wire. **SAFETY GLASSES ON, THEN PHOTO: THE WIRES AT BOTH ENDS.**
31. - [ ] USB in, then the 12 V adapter. Measure 5V to GND on the Arduino. Put it in `shared/settings.toml` (`board_5v_v`).
32. - [ ] Run `rig.bench console` and type `w`. It shows OUT and TMP once a second. TMP is about 0.8 to 0.9 V in a warm room.
33. - [ ] Put a glass over the sensor's tip. Wait until OUT stays the same, about 40 seconds. Write it down and put it in `zero_wind_v`. Set `kind = "rev_p"`. **SAFETY GLASSES ON, THEN PHOTO: THE GLASS AND THE SCREEN.**
34. - [ ] Start the console again and type `w`. Under the glass it shows close to 0 m/s. Take the glass off and blow gently: the number goes up.
35. - [ ] Glass off, fans off, nobody moves. Watch for 30 seconds. Write down the lowest and the highest OUT number it shows (of 1023). If they are at most 1 apart, calm air looks just like a stuck sensor, so tell your Claude: `stuck_within_counts` may need a change. **SAFETY GLASSES ON, THEN PHOTO: THE SCREEN.**
36. - [ ] Pull the OUT wire off A0. It says **NOT CONNECTED**. Put it back.
37. - [ ] Pull the 12 V adapter. It says **NO WIND SPEED**. It must never show 0 m/s now.

## STOP HERE

**Nobody goes on until Status says the fan power question is settled AND the rear mesh guard is on.** Then a person sets `full_wall_allowed = true`.

## Part 7: the whole wall (not allowed yet)

38. - [ ] Every fan has its own speed wire, all 3 Picos answer `s`, and Arduino pin 11 is off the hubs.
39. - [ ] In the console, turn on one fan at a time and check that the right one turns: all 35 names.
40. - [ ] Make a rehearsal plan: `rig.plan make gust_plans/rehearsal.json --used-for rehearsal --blocks 1`.
41. - [ ] No drones. Run `rig.run --real --plan gust_plans/rehearsal.json --gusts 3`. Press ENTER during the third gust. Everything stops. **SAFETY GLASSES ON, THEN VIDEO: THE WHOLE RUN.**
42. - [ ] Run all 18. Look at `gusts.csv`: 18 good gusts, and every opening time at most 100 ms.

## Part 8: how late is the wind sensor? (not allowed yet)

Do this before any flight that trains the wind estimate. A sensor that answers late gives the training the wrong wind at every moment, and our fastest gust rises in only 0.3 seconds. On someone else's drone we found a wind sensor about half a second late. This needs Parts 6 and 7 done, and the settings `rig.wind_map --real` asks for (see [the rig README](README.md#phase-0-wind-maps)). No drones.

43. - [ ] Fan power OFF. Put the sensor at the scout's spot. Hang a stiff card, about 20 x 20 cm, 5 cm in front of its tip, so it blocks the wind. Tie a long string to it, so one person **outside the lane** can pull it away sideways in one quick move. Nothing may be able to reach the fans. Try it with the fans off: the card never touches the sensor.
44. - [ ] Run `rig.wind_map --real --points check --speed low --out sensor_delay_check`. The separate folder keeps this out of the wind maps. When it says it is recording, wait 5 seconds, then pull the card away. **SAFETY GLASSES ON, THEN SLOW-MOTION VIDEO: THE CARD AND THE SENSOR TIP.** The video shows how long the card itself took.
45. - [ ] At the next question type `stop`. That ends the run. Fan power off, then put the card back. Do steps 44 and 45 five times.
46. - [ ] Give your Claude the five folders. In `wind_raw.csv`, find how long OUT takes from its first rise to two thirds of the way up to its new steady value. Write down all five times and the middle one.
47. - [ ] If the middle time is over 50 ms (proposed, a person decides), **don't train yet**. The times need a correction first.

This shows how slowly the sensor rises. It can't show a fixed wait before the rise starts, because nothing records the moment the card left on the Arduino's clock. The Arduino stamps each reading itself, so we expect that wait to be tiny, but we haven't measured it.
