# The drone control app

One screen to pick a flight, check the drone, fly it, watch it and stop it. It uses **pretend drones, unless a person starts it with `--real`**.

**Tested in simulation only. Real mode has never run on a real drone.** The pretend drone's numbers are made up, so nothing on the screen is ever a result. Real flights from here are practice, never data.

## Start it

From the main folder:

```bash
uv run --python 3.12 python -m drone_app
```

The page opens by itself. Keep the Terminal window open. Ctrl+C there closes the app when the drone is on the ground.

The pretend drone is quick: it may fly about 4 times as fast as a real one (`[drone_app.pretend]` in the settings). To practice with the real drone's slow limits, add `--like-real`. Real mode can't be quick: the program refuses it.

## One real drone

**People only, never an AI.** Our supervisor is there, safety glasses are on, and everyone is clear before you connect. One drone, low, indoors, with the fan wall unpowered and not connected.

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m drone_app --real
```

1. Close the Crazyflie app. Only one program can use the radio.
2. Pick the drone and press **Connect**. It can take 40 seconds. Nothing spins. You see both base stations, the battery, how far it is from X 1, which way it's turned and if our landing app answers.
3. Pick **Hover** or **X 1 to X 2**. They are the same flights as `python -m flight.two_marks`, with the same numbers and checks. There are no sliders and no paths on a real drone, and only **Free flight** (below) can be steered.
4. Run the checks, type `go` and press ENTER.
5. After a flight the motors are locked. Turn the drone off and on, then connect again.

**Real flights are switched off.** Until a person changes `real_flights_allowed` to `true` under `[drone_app]` in `shared/settings.toml`, you can connect and run the checks, and it never takes off.

Do these in order, and stop at the first one that goes wrong. All of them are PLANNED, none is done:

1. Fly a pretend drone on that computer. Close the page, then cover it with another window. It has to land each time.
2. Real mode, with the motors unplugged: connect, and see if the numbers look right.
3. The hover from Terminal, `python -m flight.two_marks hover`.
4. Part 1 of [docs/lost-radio-test.md](../docs/lost-radio-test.md).
5. The hover from here, then X 1 to X 2 from here.
6. Free flight on a pretend drone, until it feels easy. Then Free flight on the real one.

## Fly

1. Pick the drone, the flight and the numbers. The path redraws as you move a slider. A slider stops where the checks would say no.
2. Press **Run the checks**. If something is wrong, it says what, and what to do.
3. Type `go` and press ENTER. There is no go button, and nothing ever takes off by itself.
4. Watch it. It lands by itself at the end.

"Practice a problem" gives the pretend drone a problem, such as a low battery or a push in the air.

## The room in 3D

The room fills the screen. Drag empty space to look around, scroll to zoom, or pick a view at the top. The three round buttons change the look: day, night and blueprint.

- **The sizes come from `shared/settings.toml`.** After a new tape measurement, build the room again (below). A test fails if you forget. Width, ceiling and the corner are measured. The station spots come from the Crazyflie app. The far wall and all furniture are guesses, and the furniture says so when you point at it. The small things, the doors and the windows are only drawn. The white cabinet is left out until its new spot is measured, and the fan wall isn't drawn.
- **The light is worked out beforehand.** Blender follows light around the room, once for daylight and once for the lamps, and saves how bright every spot is. The browser only looks that up, so it stays fast.
- Some things are only effects: the lines from the base stations (real ones sweep 50 times a second and can't be seen), the light trail, the rings, the dust, and the glow. The closet mirrors reflect here, but cover the real ones when you fly.
- On a slow computer it draws fewer dots first, then drops the glow. If that isn't enough, the flat view takes over.
- The drone is drawn 2 times its real size so you can see it. It leans the way its own readings say.
- A dashed line from a base station means our furniture guesses are in the way. The station numbers on the right are what the drone really hears.
- **The 3D room only starts while the drone is on the ground.** Starting it can hold the page still for over a second, and a page that holds still makes the drone land.
- **Stopping never uses the 3D part.** If it breaks, if the browser can't draw it, or if the computer is slow at it, the flat view takes over by itself. You can also pick the flat view in Settings.

### Build the room again

Needs Python 3.13 and Blender's own Python package. It takes about 15 minutes on a 4-core computer, or 1 minute with `--quick` for a rough look.

```bash
uv run --python 3.13 --with bpy==5.2.6 --with pillow python drone_app/room_build/build_room.py
```

It writes everything in `web/room/`. Every pattern (carpet, wood, cloth) is drawn by `paints.py`. There are no photos in it.

## Free flight: drag it up, move it, drag it down

It starts on X 1, for a pretend drone or the real one. **Simulation only so far.**

1. Run the checks, type `go` and press ENTER, as for every flight. It stays on the floor.
2. Within 10 seconds, grab the drone and pull it up (in the flat view, past the line in the side view). It checks everything again, then takes off and climbs to 0.4 m. How far you pull doesn't change that.
3. Once it's up, keep dragging to move it up, down and sideways. Drag the ring on the floor to slide it level. The keys and the height slider work too. In the flat view, let go and grab it again: up and down from the side, sideways from above.
4. Drag it down to the floor and it lands gently. It also lands by itself after 60 seconds.

- Pulling it up without a typed `go` does nothing. Anything else typed or pressed before the pull, or no pull in time, throws the `go` away.
- It stays between 0.25 and 0.60 m high and within 0.30 m of the two X's, however far you drag.
- **Dragging it down is not the emergency stop.** It doesn't count as a press. ENTER or LAND still works the same: once lands, twice cuts the motors.
- All these numbers are proposed. They are in `[drone_app]`, from `free_height_m` to `drag_down_m`.

## Move it in the air

Every flight on a pretend drone. On the real one, only Free flight.

Hold an arrow key or a button, or drag the target in the view. The whole path moves with it, so a circle keeps going around in its new place, and the drone lands under where you moved it. On a path you can also change the height and the speed, and in Free flight the height. Hover and X 1 to X 2 keep their height and speed.

- The target speeds up and slows down gently (`paths.speed_up_m_s2`), and stops when you let go.
- It moves at most 0.2 m/s and 0.5 m each way, and less if the path wouldn't fit there. Both numbers are proposed.
- The safety checks follow the moved target. A drone that gets 0.30 m away from it still lands.
- A key only counts while the page keeps saying that it's held. If that stops for half a second, so does the target.
- The log gets an event called `steered` the first time.

**This is new flying behaviour, and it has never run on a real drone.** In real mode the hover and X 1 to X 2 ignore it.

## Stop

| You do this in the air | What happens |
|---|---|
| ENTER or Ctrl+C, on the page or in Terminal, or the LAND button | Lands gently |
| Any one of those a second time, however long after | The motors stop and it drops |
| Close, hide or freeze the page for 1 second | Lands gently |
| Close the Terminal window | Lands gently |

Keep the page where you can see it. If another tab or window covers all of it, the browser stops drawing it, and that counts as hidden. The 1 second is our guess (`drone_app.page_gone_s`).

Holding a key counts once. The ENTER that sends `go` doesn't count.

## How it works, simply

- **It has no flying code of its own.** It calls `fly()` in `flight/fly_path.py`, the same function the Terminal commands use. So the checks, the question, the safety rules and the landing are the same ones, from `flight/`.
- **A button press is turned into an empty line,** exactly what ENTER in Terminal makes. That's why all the ways to stop count together.
- **Two programs run at once.** One flies and one runs the web page, so a slow page can't slow down the 50 commands a second. The flying one never waits for the page.
- **The page has to prove that it's awake.** Each picture of the flight has a number, and the page sends back the number of the last one it really drew. If that's more than 1 second old, the drone lands. A page that is closed, hidden or frozen draws nothing, so one rule covers all three.
- **The pretend drone runs at real speed.** In our tests, pretend time jumps ahead. Here it follows the clock, and if the computer gets stuck, the drone goes on without us, like a real one would.
- **Only this computer can use it.** It listens on 127.0.0.1, and every command needs a random word made at each start, so another web page can't send one.

| File | What it does |
|---|---|
| `__main__.py` | Starts both programs and opens the page |
| `pilot.py` | Runs the flight, and passes on what people press |
| `setups.py` | Turns the sliders into the plans from `flight/`, and finds how far each slider may go |
| `steering.py` | Moves the target in the air. A plan that wraps the one from `flight/` |
| `checks.py` | Advice for each failed check. It decides nothing |
| `pretend.py` | The real-speed clock, and the problems to practice |
| `real.py` | Connects to one real drone, and reads it while it sits on the floor. The only file here that opens the radio, and only with `--real` |
| `server.py` | The web server |
| `web/` | The page. `page.js` starts with the part about stopping, `stage.js` draws the room, `effects.js` has the light, the glow and the trails, and `room/` is the finished room |
| `room_build/` | Builds `web/room/` with Blender. Only needed after a measurement changes |
| `web/lib/`, `web/fonts/` | Other people's work, with their licenses: three.js 0.170.0 (MIT) and the fonts Gabarito and Onest (Open Font License) |
| `browser_check.js` | Checks the page in a real browser and measures it (needs Node and Playwright) |

## Settings

They are in `[drone_app]` in `shared/settings.toml`. `real_flights_allowed` is a safety switch that only a person changes. It only does something together with `--real`.

Colors, keys and saved setups are kept by the browser on that computer.

## Measured, in simulation

On a 4-core Linux computer in Chromium, 31 Dec 2026. Not measured on a Mac, or in Safari. These are for the flat view: that computer has no graphics chip, so the 3D speed on a normal computer isn't measured yet.

| What | Number |
|---|---|
| Pictures a second | 60, longest gap 17 ms |
| Commands a second | 50, longest gap 21 ms |
| From a press to the flight acting on it, with the page kept 70% busy | 20 ms at most, in 4 presses |
| From closing, hiding or freezing the page to landing | about 1 second |

## Not finished

- Real flights. They need a person's yes, a review and every refusal the Terminal commands have.
- Two drones at once. Each drone needs its own start spot first.
