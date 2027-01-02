# The drone control app

One screen to pick a flight, check the drone, fly it, watch it and stop it. It uses **pretend drones, unless a person starts it with `--real`**.

**Tested in simulation only. Real mode has never run on a real drone.** The pretend drone's numbers are made up, so nothing on the screen is ever a result. Real flights from here are practice, never data.

## Start it

From the main folder:

```bash
uv run --python 3.12 python -m drone_app
```

The page opens by itself. Keep the Terminal window open. Ctrl+C there closes the app when the drone is on the ground.

## One real drone

**People only, never an AI.** Our supervisor is there, safety glasses are on, and everyone is clear before you connect. One drone, low, indoors, with the fan wall unpowered and not connected.

```bash
uv run --python 3.12 --with-requirements requirements.txt python -m drone_app --real
```

1. Close the Crazyflie app. Only one program can use the radio.
2. Pick the drone and press **Connect**. It can take 40 seconds. Nothing spins. You see both base stations, the battery, how far it is from X 1, which way it's turned and if our landing app answers.
3. Pick **Hover** or **X 1 to X 2**. They are the same flights as `python -m flight.two_marks`, with the same numbers and checks. There are no sliders, no paths and no steering on a real drone yet.
4. Run the checks, type `go` and press ENTER.
5. After a flight the motors are locked. Turn the drone off and on, then connect again.

**Real flights are switched off.** Until a person changes `real_flights_allowed` to `true` under `[drone_app]` in `shared/settings.toml`, you can connect and run the checks, and it never takes off.

Do these in order, and stop at the first one that goes wrong. All of them are PLANNED, none is done:

1. Fly a pretend drone on that computer. Close the page, then cover it with another window. It has to land each time.
2. Real mode, with the motors unplugged: connect, and see if the numbers look right.
3. The hover from Terminal, `python -m flight.two_marks hover`.
4. Part 1 of [docs/lost-radio-test.md](../docs/lost-radio-test.md).
5. The hover from here, then X 1 to X 2 from here.

## Fly

1. Pick the drone, the flight and the numbers. The path redraws as you move a slider. A slider stops where the checks would say no.
2. Press **Run the checks**. If something is wrong, it says what, and what to do.
3. Type `go` and press ENTER. There is no go button, and nothing ever takes off by itself.
4. Watch it. It lands by itself at the end.

"Practice a problem" gives the pretend drone a problem, such as a low battery or a push in the air.

## Move it in the air (pretend only)

Hold an arrow key or a button, or drag the target in the view. The whole path moves with it, so a circle keeps going around in its new place, and the drone lands under where you moved it. On a path you can also change the height and the speed. Hover and X 1 to X 2 keep their height and speed.

- The target speeds up and slows down gently (`paths.speed_up_m_s2`), and stops when you let go.
- It moves at most 0.2 m/s and 0.5 m each way, and less if the path wouldn't fit there. Both numbers are proposed.
- The safety checks follow the moved target. A drone that gets 0.30 m away from it still lands.
- A key only counts while the page keeps saying that it's held. If that stops for half a second, so does the target.
- The log gets an event called `steered` the first time.

**This is new flying behaviour. Nobody has approved it for a real drone, so real mode ignores it.**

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
| `web/` | The page. `page.js` starts with the part about stopping |
| `browser_check.js` | Checks the page in a real browser and measures it (needs Node and Playwright) |

## Settings

They are in `[drone_app]` in `shared/settings.toml`. `real_flights_allowed` is a safety switch that only a person changes. It only does something together with `--real`.

Colors, keys and saved setups are kept by the browser on that computer.

## Measured, in simulation

On a 4-core Linux computer in Chromium, 31 Dec 2026. Not measured on a Mac, or in Safari.

| What | Number |
|---|---|
| Pictures a second | 60, longest gap 17 ms |
| Commands a second | 50, longest gap 21 ms |
| From a press to the flight acting on it, with the page kept 70% busy | 20 ms at most, in 4 presses |
| From closing, hiding or freezing the page to landing | about 1 second |

## Not finished

- Real flights. They need a person's yes, a review and every refusal the Terminal commands have.
- Two drones at once. Each drone needs its own start spot first.
