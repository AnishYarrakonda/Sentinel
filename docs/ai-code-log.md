# AI code log

The fair lets AI write starting code only if we say which parts it wrote and keep the prompts. Add a row for every file AI writes or changes. If a prompt wasn't saved, write "unknown". Don't guess.

| Date | File | What AI wrote | Prompt |
|---|---|---|---|
| 24 Nov 2026 | `docs/rig-firmware-spec.md` | Written by Claude in a planning chat | Unknown (not saved with the files) |
| 24 Nov 2026 | `firmware/rig_controller/rig_controller.ino` | Written by Claude Code | Written from `docs/rig-firmware-spec.md`. The exact words typed are unknown |
| 24 Nov 2026 | `firmware/rig_controller/README.md` | Who wrote it wasn't recorded. Treat it as AI-written | Unknown |
| 26 Dec 2026 | `drones/fly_both.py` | First version, written by Claude | Unknown (in an older chat) |
| 27 Dec 2026 | `drones/fly_both.py` | Rewritten by Claude after the first tries: sets position to zero before takeoff, restarts the drones by radio, tests the Flow decks, checks the radio link and tries again by itself. After the first flight: a crash fix, and more readings saved | Unknown (in an older chat) |
| 28 Dec 2026 | `README.md`, `.gitignore`, `docs/ai-code-log.md`, `tests/test_fly_both.py`, and the "Update, 28 Dec" note in the rig README | All written by Claude | Prompt 1 below |
| 28 Dec 2026 | `drones/fly_both.py`, `tests/test_fly_both.py`, `README.md` | Changed by Claude: lowest takeoff battery raised from 3.8 V to 4.1 V, with the test and README to match | Prompt 2 below |
| 28 Dec 2026 | `drones/fly_both.py`, `tests/test_fly_both.py` | Changed by Claude after a review: stops after a motor cut, measures drift in a straight line, cuts the motors on a broken position reading, plus 4 new tests | Prompt 3 below |
| 28 Dec 2026 | `firmware/rig_controller/rig_controller.ino`, both READMEs | Changed by Claude after the same review: a gust is refused if the flap switch is already pressed (version 1.1), with notes to match | Prompt 3 below |
| 28 Dec 2026 | `shared/` (settings, coordinates, clocks, warning message, log files), `sim/` (the simulator), `tests/test_shared.py`, `tests/test_sim.py`, `.github/workflows/tests.yml`, `requirements.txt`, and the new parts of `README.md` and `.gitignore` | All written by Claude. The numbers in `shared/settings.toml` come from the approved plan and the team's measurements, except the `[sim]` ones, which Claude made up for testing | Prompt 4 below |
| 28 Dec 2026 | `drones/fly_both.py`, `tests/test_fly_both.py`, `README.md` | Changed by Claude: lands gently instead of cutting the motors when something goes wrong, lands at 0.3 m of drift instead of cutting at 0.5 m, and one drone's lost radio no longer makes the other one drop. 13 more tests | Prompt 5 below |
| 28 Dec 2026 | `shared/settings.toml` | Changed by Claude: the two base station spots were swapped, so station 2 is on the cabinet. A team member gave the right spots | Part of the message: "base station mix-up, yeah, I actually put 2 on the cabinet. Just fix it." |
| 28 Dec 2026 | `shared/settings.py`, `shared/settings.toml`, `shared/clocks.py`, `shared/gust_log.py`, `sim/run_gust.py`, both test files for them, and the READMEs | Changed by Claude after a review: a run refuses to start if its warning settings or battery labels are unknown, a device that restarted is caught, each gust row is saved right away, a `flight_number` column, and blocks of 18 | Prompt 6 below |
| 28 Dec 2026 | `rig/`, `firmware/fan_pico/`, `tests/test_rig.py`, `tests/arduino_on_pc/` | All written by Claude: the gust runner, the fan patterns, one stop for everything, the bench programs and checklist, the Pico program and its wiring table | Prompt 7 below |
| 28 Dec 2026 | `firmware/rig_controller/` (version 1.2), `shared/settings.toml`, `shared/settings.py`, `shared/warning.py`, `sim/pretend_boards.py`, `sim/run_gust.py`, `tests/test_shared.py`, `tests/test_sim.py`, and the READMEs | Changed by Claude: the Arduino reports the flap switch during a gust, tells its time and stops itself after 1 quiet second. New settings for the fans and gust order. The warning with the shorter trip waits one radio hop | Prompt 7 below |
| 28 Dec 2026 | `shared/settings.toml` | More `[analysis]` settings, and pretend values for them, added by Claude | Prompt 8 below |
| 28 Dec 2026 | `control/`, `estimator/`, `tests/test_control.py`, `tests/test_estimator.py`, `docs/controller-design-note.md`, the new groups in `shared/settings.toml`, a one-line fix in `sim/wind.py` with its test, and small changes to the READMEs, `requirements.txt` and `.gitignore` | All written by Claude. The PID numbers come from Bitcraze's firmware, release 2026.08. The learning idea comes from Lamb et al., arXiv 2310.09502 | Prompt 9 below |
| 28 Dec 2026 | `control/follower.py`, `control/warning_response.py`, `control/freeze.py`, `tests/test_control.py`, `rig/BENCH-CHECKLIST.md`, `firmware/rig_controller/README.md`, `README.md` | Changed by Claude after a review: a reset also forgets the last warning, the freeze covers the gust types, the radio delay, the path, the fans and the warning route, and a warning to keep hands off the flaps while the servo has power | Prompt 10 below |
| 28 Dec 2026 | `drones/battery_test.py`, `tests/test_battery_test.py`, and two lines in `README.md` | All written by Claude: a 10 second hover on each battery, and the rule for calling the two kinds different, set before any flight | Prompt 15 below |
| 28 Dec 2026 | `rig/session.py`, `tests/test_rig.py` | Changed by Claude after a review: only gusts without a flap switch time, two in a row, end a session. A drone a little off its spot doesn't | Review comment on pull request 11: "Please count only gusts with no flap switch time or a board fault, and add a test." |
| 28 Dec 2026 | `drones/fly_both.py`, `tests/test_fly_both.py`, `README.md` | Changed by Claude: in the air, ENTER once lands both drones and ENTER a second time cuts the motors. A lost keyboard lands both. Tests for all of it. Simulation only | Prompt 12 below |
| 28 Dec 2026 | `analysis/` (log checker, discard rules, measures, statistics, Phase 0 outputs, charts, pretend data), `tests/test_analysis.py`, the new `[analysis]` and `[pretend]` settings in `shared/settings.toml`, and small additions to `requirements.txt`, `.gitignore` and `README.md` | All written by Claude. The names of most `[analysis]` settings come from another team member's Claude, in pull request 7. The `[pretend]` numbers are made up | Prompt 8 below. The same prompt was also run by a second team member's Claude, which wrote this part |
| 28 Dec 2026 | `control/`, `shared/gust_log.py`, `rig/session.py`, `sim/run_gust.py`, `tests/test_control.py`, `docs/controller-design-note.md` | Changed by Claude after a review: three new columns in `gusts.csv` say if and when the learning part switched off, and how far its numbers had moved when the gust started | Same work as Prompt 9 below, plus a review by a teammate's Claude |
| 28 Dec 2026 | `flight/`, `warning/` (with the C code in `warning/drone_app/`), `tests/test_flight.py`, `tests/test_warning_routes.py`, the new groups in `shared/settings.toml`, and the new parts of `README.md`, `.gitignore` and the test workflow | All written by Claude. The limits come from the approved plan. The other new numbers are Claude's proposals and say so | Prompt 11 below |
| 28 Dec 2026 | `flight/flight.py`, `flight/fly_path.py`, `flight/README.md`, `README.md`, `tests/test_flight.py` | Changed by Claude: ENTER once lands every drone, ENTER twice cuts every motor. The old `x` key is gone | Prompt 12 below |
| 28 Dec 2026 | `drones/fly_both.py`, `flight/gust_side.py`, `analysis/logs.py`, `analysis/run_all.py`, `control/freeze.py`, the tests for them, and `README.md` | Changed by Claude after a review: ENTER still works after Ctrl+D, a closed window lands the drones, a warning left over from one gust can't reach the next, the freeze covers the path sizes, and real results stop if an analysis choice changed after the gusts were flown | Prompt 10 below |
| 28 Dec 2026 | `flight/gust_session.py`, `warning/gust_watch.py`, `tests/test_gust_session.py`, and small changes in `flight/flight.py`, `flight/fly_path.py`, `flight/pretend.py`, `flight/radio_drone.py`, `shared/settings.toml`, the READMEs and the test workflow | All written by Claude: one program that runs the fan wall, both drones, the warning and the controller together | Prompt 13 below |
| 28 Dec 2026 | `flight/gust_session.py`, `tests/test_gust_session.py`, `README.md` | Changed by another of the team's Claudes after its review: the rig and the flight can't use the controller at the same moment, a practice flight can't use up gusts of the main plan, and Ctrl+C before takeoff also stops the rig | Prompt 10 below |
| 28 Dec 2026 | `rig/reference.py`, `flight/gust_side.py`, `flight/gust_session.py`, `tests/test_gust_session.py` | Changed by Claude after a review by another of the team's Claudes: a reference warning was logged as sent twice, so the log checker threw those gusts out. A new test runs a pretend session and then the checker | Same work as Prompt 13 below, plus the review |
| 28 Dec 2026 | `analysis/run_all.py`, `analysis/results.py`, `analysis/README.md`, `tests/test_analysis.py` | Changed by Claude: counts the gusts where the learning part switched itself off, and shows the answers with and without them | Part of a note from another of the team's Claudes: "Please count the switched-off gusts in T4 to T6, and show the result with and without them. Don't throw them out" |
| 28 Dec 2026 | `analysis/run_all.py`, `analysis/README.md`, `tests/test_analysis.py` | Changed by Claude: the number of gusts thrown out for tilt in each test stands next to the main result | Part of a note from another of the team's Claudes: "They'd also like the number of gusts thrown out for tilt in each test shown right next to the main result" |
| 28 Dec 2026 | `rig/wind_sensor.py`, `firmware/rig_controller/` (version 1.3), small changes in `rig/`, `sim/pretend_boards.py`, `shared/gust_log.py` and `shared/settings.toml`, the tests, the bench checklist and the READMEs | Written by Claude: reads the wind sensor on the Arduino's clock and logs it before and during every gust. The speed formula is the sensor maker's | "Write the wind sensor reader. [...] A missing, stuck or out-of-range sensor must show as missing, never as calm. [...] keep voltage to wind speed in one swappable place, look up its real wiring and formula from the maker, and leave calibration numbers as unknown." |
| 28 Dec 2026 | `rig/wind_sensor.py`, `rig/session.py`, `rig/bench.py`, `tests/test_rig.py`, the bench checklist and the rig README | Changed by Claude after a review: a sensor is only called stuck if the gust doesn't change its number either, so calm air before a gust still counts | "Please use the gust itself as the test: call the sensor stuck only if its number also doesn't move after the flaps open [...]. If a gust can't reach the sensor's spot, say can't tell, not stuck." |
| 28 Dec 2026 | `shared/settings.toml`, `rig/wind_map.py`, `rig/README.md`, `tests/test_rig.py` | Changed by Claude: the Phase 0 choices in the team's Decisions log (fan patterns, 5 second wait, 40, 60 and 80 percent as starting guesses). Real fans are still refused, with a test | "Put TD20, TD21, TD75, TD76 and TD77 on the Phase 0 page and in the settings [...]. Real boards must still be refused after these numbers are filled in. Please keep a test that shows that." |
| 28 Dec 2026 | `rig/wind_map.py`, a shared writing step in `rig/wind_sensor.py`, small changes in `rig/pretend.py`, `shared/gust_log.py` and `shared/settings.toml`, `tests/test_rig.py` and the READMEs | Written by Claude: records the wind at each point with the flaps held open, no gusts, for the Phase 0 wind maps. The points come from the draft Phase 0 page. Simulation only | "Write the missing piece: a program that records wind with no gusts, for the Phase 0 wind maps. It should follow the steps on the draft Phase 0 page, name runs Phase0-map the way analysis/ expects, leave gust_number empty, and save the sensor's position with every reading. It has to refuse real boards while run.purpose isn't allowed [...] and stop everything on ENTER. [...] If the page isn't clear on something, don't pick for the team." |
| 28 Dec 2026 | `drones/fly_both.py`, `drones/battery_test.py`, `flight/flight.py`, `flight/fly_path.py`, `flight/gust_session.py`, the tests for them, `README.md` and `flight/README.md` | Changed by Claude: in the air, the first Ctrl+C lands every drone and a second one cuts the motors. ENTER and Ctrl+C count together. Simulation only | Prompt 17 below |
| 28 Dec 2026 | `control/pretend_gust.py`, `tests/test_control.py` | Changed by Claude: a pretend gust makes only the fitted file that is missing, instead of stopping | "Only make the file that is missing, in control/pretend_gust.py, and add a test." |
| 28 Dec 2026 | `warning/drone_app/src/landing.c` and `landing.h`, `flight/pretend_landing.py`, `tests/test_landing.py`, changes in `warning/drone_app/src/warning_app.c`, `warning/packets.py`, `flight/flight.py`, `flight/safety.py`, `flight/pretend.py`, `flight/radio_drone.py`, `tests/test_flight.py`, `tests/test_gust_session.py`, `tests/test_warning_routes.py` and the READMEs | Written by Claude: the drone lands by itself, gently, if it stops hearing the computer, and the programs in `flight/` refuse to fly without it. Simulation only | Prompt 16 below |
| 28 Dec 2026 | `sim/room.py`, `sim/fly_room.py`, `tests/test_room.py`, the guesses for them in `shared/settings.toml`, `sim/README.md` and the test workflow | All written by Claude: the walls and furniture as boxes, what each base station can see, and a picture from above of a pretend flight. Simulation only | Part of a note from another of the team's Claudes: "A PRETEND VERSION OF THE REAL ROOM. [The captain] wants to try everything in a simulation of the room, as accurate as we can make it, before doing it in person. [...] Suggested first step: the walls, the furniture and the base station view, then one picture from above of a pretend flight in the room. [...] Keep every guess in the settings, marked as a guess" |
| 29 Dec 2026 | `sim/trouble.py`, `tests/test_trouble.py`, new furniture guesses in `shared/settings.toml`, and changes in `sim/room.py`, `sim/fly_room.py`, `sim/README.md` and `README.md` | All written by Claude: where a pretend drone ends up in the room if it lands early, drifts, or loses its radio or tracking. The furniture sizes were worked out from photos by another of the team's Claudes. Simulation only | From the note in the row about `sim/room.py`: "Where do the drones go if they land, drift or lose the radio?" |
| 29 Dec 2026 | `sim/wind.py`, `sim/pretend_drones.py`, `flight/pretend.py`, small changes in `sim/trouble.py`, `sim/run_gust.py`, `rig/pretend.py`, `control/pretend_gust.py`, `flight/gust_session.py`, `flight/fly_path.py` and `shared/settings.toml`, the tests and the sim README | All written by Claude: the pretend wind spreads and gets rough at the edges, and a pretend drone takes a moment to lean, slides when it can't see where it is, and falls instead of sinking. Simulation only. The wind's shape comes from arXiv 2309.00458, the rest is made up | Part of a note from another of the team's Claudes: "Better wind and drone motion can come after." |
| 29 Dec 2026 | `shared/settings.toml`, `tests/test_room.py` and the test count in `README.md` | Changed by Claude: base station 2's planned spot moved to the front edge of the cabinet, because the cabinet hid the drones from it in the pretend room. Still a guess until the cabinet is measured | Part of a note from another of the team's Claudes: "move base station 2's planned spot in the settings to the front edge" |
| 29 Dec 2026 | `rig/gust_map.py`, `flight/phase0.py`, `sim/calibration_day.py`, `tests/test_calibration.py`, and changes in `rig/plan.py`, `rig/session.py`, `rig/wind_map.py`, `flight/gust_session.py`, `flight/gust_side.py`, `flight/fly_path.py`, `flight/paths.py`, `analysis/`, `sim/wind.py`, `shared/settings.toml`, the READMEs and the test workflow | All written by Claude: the Phase 0 programs that were missing, a rehearsal of the whole calibration, gusts that always start at the same spot of the path, and fixes in the Phase 0 analysis. Simulation only | Part of a note from another of the team's Claudes: "Follow the field manual and the Phase 0 rule page, step by step, running the real commands in pretend mode, through to the analysis of the pretend Phase 0 logs. Look for commands that fail, missing programs or outputs [...]. Fix code problems in small pull requests from the current main, with tests" |
| 29 Dec 2026 | `warning/drone_app/src/wind_app.c`, `wind_app.h` and `Kbuild`, `tests/test_drone_app.py`, small changes in `warning_app.c`, `estimator/export_c.py`, two older tests and the READMEs. `wind_math.c` and `wind_math.h` moved from `estimator/onboard/` unchanged | All written by Claude: the scout's wind estimate and the gentle landing are now one drone app, because a drone holds only one. The landing always comes first. Tested on a computer and built with the maker's firmware, not on a drone | From a note by one team member's Claude: "Join the wind estimate app and the landing app into one drone app. [...] The gentle landing has to behave exactly as reviewed, and the wind estimate must never delay or block it." |
| 29 Dec 2026 | `firmware/fan_pico/README.md` and one line in `firmware/rig_controller/README.md` | Text written by Claude, no code changed: what the first bench tests on a real Pico, level shifter and fan showed. A team member did the tests | No separate prompt. From the team's task list, written by Claude: "Update firmware/fan_pico/README.md. It still says the fan program has never run on a real Pico." |
| 30 Dec 2026 | `flight/two_marks.py`, `tests/test_two_marks.py`, and the new part of `flight/README.md` | All written by Claude: a practice hover over X 1 and a trip from X 1 to X 2, on top of the flying and safety code that was already there. Simulation only | Prompt 18 below |
| 30 Dec 2026 | `shared/settings.toml`, `sim/fly_room.py`, `sim/README.md`, `tests/test_room.py` and `tests/test_trouble.py` | Changed by Claude: the real base station spots from the Crazyflie app's position setup, the side walls to match, the furniture guesses moved with them, and the white cabinet left out until it's measured. A team member did the setup and the tape measuring. Simulation only | Part of a note from another of the team's Claudes: "shared/settings.toml still has the old base station spots. [...] Please check what the code uses those spots for, then update them through a pull request in the usual way." |
| 31 Dec 2026 | `flight/steps.py`, `flight/fly_path.py`, `flight/phase0.py`, `flight/paths.py`, `flight/gust_side.py`, `flight/gust_marks.py`, `warning/routes.py`, `rig/session.py`, `analysis/phase0.py`, `sim/calibration_day.py`, `shared/settings.toml`, `tests/test_calibration.py`, `README.md`, `flight/README.md`, `analysis/README.md`, `docs/controller-design-note.md` and this log | All written by Claude. `steps.py` is new, the rest are changes: programs for the three controller recordings on the draft Phase 0 page (5 cm steps, a warning lean raised slowly, the scout on its path in gusts), their tests, and the rehearsal of Phase 0 now includes them. Simulation only | Prompt 19 below |
| 31 Dec 2026 | `sim/dodge.py`, `tests/test_dodge.py`, `sim/README.md` | All written by Claude: a simulation of an idea that isn't in the approved plan, where the follower climbs out of a gust's way instead of bracing. The setup was suggested to the team by email. The height control numbers come from Bitcraze's firmware, release 2026.08. Simulation only, with guessed wind and motion | From another of the team's Claudes: "does the setup [...] work, and how does dodging compare with bracing?" |
| 31 Dec 2026 | `analysis/phase0.py`, `analysis/run_all.py`, `analysis/pretend_data.py`, `analysis/logs.py`, `control/freeze.py`, `rig/reference.py`, `sim/run_gust.py`, `sim/calibration_day.py`, `shared/settings.py`, `shared/settings.toml`, `tests/test_analysis.py`, `tests/test_calibration.py`, `tests/test_control.py`, `tests/test_rig.py`, `tests/test_shared.py`, `tests/test_sim.py`, `README.md`, `analysis/README.md`, `control/README.md`, `flight/README.md` and this log | Changed by Claude: the code follows the Phase 0 answers. The helix can't be picked or frozen for the main tests, the test wind needs 2 m/s at the scout spot, wind has to add at least 2 cm of drift, and each gust type has its own travel time. Simulation only | Prompt 20 below |
| 31 Dec 2026 | `sim/trust.py`, `sim/trust_gusts.py`, `sim/trust_ranges.toml`, `tests/test_trust.py`, `docs/trust-model.md`, and the new parts of `README.md` and `sim/README.md` | All written by Claude: the learned trust model from section 29 of the approved plan, in simulation only, with guessed values | Prompt 22 below |
| 31 Dec 2026 | `rig/plan.py`, `tests/test_calibration.py`, the test count in `README.md` and this log | Changed by Claude: the real Phase 0 gust flights crashed before takeoff, because their gust list (`OneKind`) had no list of earlier tries. It has an empty one now. Two new tests run every real-mode check without hardware, and check that each safety hold still stops every one of these flights. Simulation only | No separate prompt. From the team's task list, written by Claude: "Fix the real mode of the Phase 0 gust flights. With both safety holds lifted in a test, battery, lean, spread, brace and scout would all crash before takeoff, because their gust list (OneKind) has no 'tries'. Add a test that runs every real-mode check without hardware." |
| 31 Dec 2026 | `flight/gust_session.py`, `flight/phase0.py`, `shared/settings.toml`, `tests/test_gust_session.py`, `tests/test_calibration.py`, `README.md`, `flight/README.md` and this log | Changed by Claude: a real gust session refuses a path where the edge of the scout comes within 0.10 m of the wind sensor. The check was only in the scout recording before, and moved to the checks that every gust flight shares. A new safety hold in the settings also refuses every real scout recording until the sensor's spot is settled. Six new tests. Simulation only | No separate prompt. From the team's task list, written by Claude: "Make the real main tests refuse a path where the scout passes too close to the wind sensor, like the scout recording does now." The hold is from a note by another of the team's Claudes: "please make the code refuse every real scout recording until TD123 is settled, with a message that names TD123, behind one line in shared/settings.toml that only a person changes. Pretend runs stay allowed." |
| 31 Dec 2026 | `sim/warning_map.py`, `sim/warning_map_inputs.toml`, `tests/test_warning_map.py`, a fix in `control/pretend_gust.py`, and the new parts of `sim/README.md` and `README.md` | All written by Claude: a simulated map of when a scout warning helps and when it comes too late, and a step that saves a dated prediction once Phase 0 numbers exist. After a review by another of the team's Claudes, the pretend follower follows the real flight code's rule for late warnings. Simulation only. Every starting number is a guess for now. The low end of the wind's push comes from gym-pybullet-drones | A team member asked for computer simulations. The job was written by another of the team's Claudes: "a map of when a scout warning helps the follower and when it comes too late, across wind speed, drone spacing and added delay. Simulation only. [...] Don't tune inputs to make the warning look better; report it if it helps little." |
| 31 Dec 2026 | `analysis/controller_recordings.py`, `analysis/phase0.py`, `analysis/run_all.py`, `analysis/logs.py`, `analysis/pretend_data.py`, `shared/settings.toml`, `tests/test_analysis.py`, `tests/test_calibration.py`, `README.md`, `analysis/README.md`, `flight/README.md` and this log | All written by Claude. `controller_recordings.py` is new, the rest are changes: answers from the three controller recordings (the delay from command to lean, the error at each warning lean, and how well the wind estimate matches the sensor while the scout moves). The settings only got planted answers for pretend data. Eight new tests. Simulation only | No separate prompt. From the team's task list, written by Claude: "Work out answers from the three controller recordings in analysis/: the delay from command to lean, the warning lean that helps most, and how well the scout's wind estimate matches the sensor while it moves." |
| 31 Dec 2026 | `control/warning_response.py`, `flight/gust_session.py`, `sim/trust_gusts.py`, `tests/test_control.py`, `tests/test_gust_session.py`, `README.md`, `control/README.md`, `docs/trust-model.md` and this log | Changed by Claude: the follower obeys the second warning message (how long the gust lasted) even when it comes after the gust has reached the follower, if the first message came in time. Only the first length for each gust counts. In `flight/gust_session.py` and `sim/trust_gusts.py` only comments changed. Eight new tests. Simulation only. Another of the team's Claudes picked this option. No person has confirmed it yet | No separate prompt. From the team's task list, written by Claude: "Make the follower obey the scout's second message (how long the gust lasted) even when it comes after the gust has reached the follower, if the first message came in time. Same rule for the scout and reference warnings and for both controllers." |
| 31 Dec 2026 | `flight/two_marks.py`, `tests/test_two_marks.py`, `flight/README.md`, `warning/drone_app/README.md` | Changed by Claude: the practice flight between the X's works for either drone, refuses on a weak base station signal and lands if the position jumps. Simulation only | Prompt 23 below |
| 31 Dec 2026 | `flight/README.md` | Corrected by Claude after a review: when the position jumps, the drone lands over the newest reading, which can be a false one. Words only, no code | Prompt 23 below |
| 31 Dec 2026 | `docs/trust-model.md`, `sim/trust.py` | Changed by Claude: the trust model trained again with the rule that obeys the late second message, why that rule helps in one simulation and hurts in another, and a clearer picture | No new prompt from a person. Same work as Prompt 22 |
| 31 Dec 2026 | `sim/stress_analysis.py`, `tests/test_stress.py`, `docs/stress-test.md`, `analysis/`, `control/freeze.py`, `flight/gust_marks.py`, `flight/gust_side.py`, `rig/session.py`, `rig/plan.py` and their READMEs | Written and changed by Claude: thousands of pretend experiments and broken logs to test the data checks and the statistics, and fixes for what broke. Pretend data only | Prompt 31 below |
| 31 Dec 2026 | `drones/fly_both.py`, `drones/landing_test.py`, `tests/test_fly_both.py`, `tests/test_landing_test.py`, `docs/lost-radio-test.md`, `README.md`, `warning/drone_app/README.md`, `.gitignore` and this log | Written and changed by Claude: a drone in `fly_both.py` that loses its radio is landed by our app on the drone, instead of dropping. It won't fly if the app doesn't answer. A new practice program and the steps for people to test that landing on a real drone. Simulation only | Prompt 24 below |
| 31 Dec 2026 | `drones/fly_both.py`, `tests/test_fly_both.py`, `docs/lost-radio-test.md`, `README.md` and this log | Changed by Claude: in the air, `fly_both.py` lands both drones if a drone's landing app stops answering "I'm still here" for about a second. It used to trust a reading that keeps coming even if the app has stopped. The steps for the real landing test now say to start on X 1. Seven new tests. Simulation only | Prompt 25 below |
| 31 Dec 2026 | `flight/flight.py`, `flight/safety.py`, `tests/test_flight.py`, `flight/README.md`, `README.md` and this log | Changed by Claude: the programs in `flight/` land every drone if a drone's landing app stops answering "I'm still here" in the air for about a second, the same rule as in `fly_both.py`. Seven new tests. Simulation only | Prompt 26 below |
| 31 Dec 2026 | `claude_control/Code.gs`, `claude_control/index.html`, `claude_control/appsscript.json`, `claude_control/README.md`, `claude_control/pictures/`, `tests/claude_control/fake_google.js`, `tests/claude_control/code_test.js`, `tests/claude_control/page_check.js`, `tests/test_claude_control.py`, `README.md` and this log | All written by Claude: a web page on a Google Sheet to see what each of our three Claudes is doing, ask one to pause, set the order of jobs and answer questions, with its tests and setup steps. The pictures are of the page with pretend data. Tested on pretend data, not in Google yet. It controls no drone, fan or motor | Prompt 27 below |
| 31 Dec 2026 | `drone_app/` (the programs, the page, its README and `browser_check.js`), `tests/test_drone_control_app.py`, the new `[drone_app]` group in `shared/settings.toml`, `README.md`, `.gitignore` and this log | All written by Claude: the drone control app, one screen to set up, check, fly, watch and stop a flight. It uses the flying and safety code in `flight/` as it was. Pretend drones only, and it can't open the radio. 43 new tests. Simulation only | Prompt 28 below |
| 31 Dec 2026 | `drones/fly_both.py`, `shared/settings.toml`, `tests/test_fly_both.py`, `tests/test_landing_test.py`, `README.md` and this log | Changed by Claude: in `fly_both.py` each drone has its own start spot, read from the settings, and has to sit near it. Two drones are refused if the spots are missing, too close together or not confirmed by a person, or if a drone has no Lighthouse deck. The real spots are still unknown. Nine new tests. Simulation only | Prompt 29 below |
| 31 Dec 2026 | `drone_app/steering.py` (new), `drone_app/pilot.py`, `drone_app/server.py`, `drone_app/web/page.js`, `drone_app/browser_check.js`, `tests/test_drone_control_app.py`, `shared/settings.toml`, `README.md`, `drone_app/README.md` and this log | All written by Claude: changing the position, height and speed in the air, in the drone control app, for pretend drones only. 16 new tests. Simulation only. No person has approved it for a real drone | Prompt 28 below |
| 31 Dec 2026 | `benchmarks/public_flights/`, `tests/test_public_flights.py`, and the new lines in `README.md` | All written by Claude: a side check of the wind formula and the wind network on two sets of public flights by other researchers, one indoors and one outdoors. Not our data, not our experiment | Prompt 30 below |
| 31 Dec 2026 | `drone_app/server.py`, `drone_app/browser_check.js`, `tests/test_drone_control_app.py` and this log | Changed by Claude: a page that connects before the first news now waits for it instead of losing its connection, with a new test. The browser check waits until the "go" box is ready before it types. Simulation only | The last quote of Prompt 28 below |
| 31 Dec 2026 | `claude_control/Code.gs`, `claude_control/index.html`, `claude_control/appsscript.json`, `claude_control/README.md`, `claude_control/pictures/`, the tests in `tests/claude_control/`, `tests/test_claude_control.py`, `README.md` and this log | Changed by Claude: a menu in the sheet opens the same page in a window, because Google's guide says the web page may not be able to open its own sheet. New setup steps, one more small permission (showing a window in the sheet), and a test. Tested on pretend data, not in Google yet | Prompt 32 below |
| 31 Dec 2026 | `drones/fly_both.py`, `flight/two_marks.py`, `tests/test_fly_both.py`, `README.md` and this log | Changed by Claude: two drones don't fly if either one hardly hears a base station. The rule is the one `two_marks.py` already had, moved into a function both programs use. No limit was changed. If no station was heard at all, the message now says "the whole time" instead of "inf s". Six new tests. Simulation only | Prompt 33 below |
| 31 Dec 2026 | `drones/fly_both.py`, `tests/test_fly_both.py`, `docs/lost-radio-test.md`, `README.md` and this log | Changed by Claude: if a drone loses both base stations in the air for 0.5 s, both drones land. That never cuts the motors, and the landing goes on if the stations come back. They also land if only the base station readings stop for 1 second. Six new tests. Also a props-off check of the extra radio messages, for people to do. Simulation only | Prompt 34 below |
| 1 Jan 2027 | `drone_app/real.py` (new), `tests/test_drone_app_real.py` (new), `tests/stand_in_radio.py` (new), `drone_app/pilot.py`, `setups.py`, `server.py`, `checks.py`, `__main__.py`, `web/`, `browser_check.js`, `shared/settings.toml`, `README.md`, `drone_app/README.md` and this log | All written by Claude: real mode in the drone control app. It connects to one real drone, shows its battery, base stations and position, and flies the hover and X 1 to X 2 with the code in `flight/` as it was. Real flights stay switched off. 21 new tests. Simulation only, never run on a real drone | Prompt 35 below |
| 1 Jan 2027 | `tests/test_drone_app_free.py` (new), `drone_app/pilot.py`, `setups.py`, `steering.py`, `server.py`, `__main__.py`, `web/`, `browser_check.js`, `tests/test_drone_control_app.py`, `shared/settings.toml`, `README.md`, `drone_app/README.md` and this log | All written by Claude: Free flight in the drone control app. Type go, drag the drone up to take off, move it, drag it down to land. It works for a pretend drone and in real mode, and real flights stay switched off. The code in `flight/` wasn't changed. 22 new tests. Simulation only, never run on a real drone | Prompt 36 below |
| 1 Jan 2027 | `drone_app/web/stage.js` (new), `room3d.js` (new), `page.js`, `page.css`, `page.html`, `drone_app/setups.py`, `server.py`, `pilot.py`, `browser_check.js`, `tests/test_drone_control_app.py`, `shared/settings.toml`, `README.md`, `drone_app/README.md` and this log. Added from others: `drone_app/web/lib/` (three.js 0.170.0, only its import lines changed) and `drone_app/web/fonts/` | All our own files written by Claude: the room in 3D, dragging the drone in it, a new look with three themes, and a flat view that takes over if 3D fails or is slow. No flight rule was changed. Simulation only, never run on a real drone | Prompt 37 below |
| 1 Jan 2027 | `drone_app/room_build/` (new), `drone_app/web/room/` (new, made by that program), `drone_app/web/effects.js` (new), `stage.js`, `room3d.js`, `page.js`, `page.css`, `drone_app/setups.py`, `pilot.py`, `server.py`, `__main__.py`, `browser_check.js`, `tests/test_drone_control_app.py`, `tests/test_drone_app_free.py`, `shared/settings.toml`, `README.md`, `drone_app/README.md` and this log. Added from others: five more three.js files in `drone_app/web/lib/` | All our own files written by Claude: a realistic 3D room with light simulated in Blender, effects, and quicker limits for pretend drones only. Claude shaped the furniture by looking at the team's photos. No photo is in the repo. The real drone's limits weren't changed. Simulation only, never run on a real drone | Prompt 38 below |
| 1 Jan 2027 | `drone_app/web/page.js`, `browser_check.js`, `drone_app/README.md` and this log | Written by Claude: the 3D room never starts while a drone is in the air or about to fly, because that could make the drone land by itself. Claude found it while reviewing. Simulation only | No new prompt, a safety fix to the work of Prompt 38 |
| 1 Jan 2027 | `drone_app/server.py`, `web/stage.js`, `room3d.js`, `page.js`, `browser_check.js`, `tests/test_drone_control_app.py`, `.gitignore`, `README.md`, `drone_app/README.md` and this log. Taken out: `drone_app/room_build/` and `drone_app/web/room/` | Written by Claude: the finished 3D room and the program that builds it are kept outside this repo, and the app loads the room from a folder on the computer. Without it the app stays flat. Simulation only | Prompt 41 below |
| 1 Jan 2027 | `docs/final-plan-settings.md` (new), and changes in `flight/paths.py`, `flight/fly_path.py`, `flight/gust_session.py`, `flight/phase0.py`, `shared/settings.toml`, `shared/settings.py`, `shared/warning.py`, `warning/gust_watch.py`, `analysis/measures.py`, `analysis/phase0.py`, `analysis/run_all.py`, `control/freeze.py`, `control/pretend_gust.py`, `sim/pretend_paths.py`, `sim/pretend_drones.py`, `sim/fly_room.py`, `sim/run_gust.py`, `sim/trouble.py`, seven test files and the READMEs | Changed by Claude: a straight line across the wind, the push in the wind direction as another way to measure, and a correction for how fast a gust's front really moves. All three are off, and real flights refuse them until the fair's safety committee says yes. Simulation only | Prompt 39 below |
| 1 Jan 2027 | `estimator/train.py`, `tests/test_estimator.py`, `estimator/README.md`, `rig/BENCH-CHECKLIST.md`, `README.md` and this log | Changed by Claude: the training program also shows a straight-line fit, only to compare with the formula and the network. New steps for people to measure how late the wind sensor is. One new test. Pretend data only, and nobody has done the steps | Prompt 40 below |
| 1 Jan 2027 | `README.md`, `warning/drone_app/README.md` and this log | Changed by Claude: text only. They said the drones' app was on one drone or none. It's been on both since 31 Dec | No new prompt, from the team's task list |

On 24 Nov, Claude Code also compiled the rig program and put it on the Arduino. That changed no code.

Our notes don't record a team member editing any of these files by hand. If you did, add a row.

## Prompts

**Prompt 1 (28 Dec 2026), the part of the setup message about this work.** Names are swapped for [teammates] because this repo is public.

> First pull request: a README, a folder layout, a .gitignore, fly_both.py and the rig program. Check the Notes Channel and open branches first in case [teammates] already started.
>
> Before every push, check the files AND the commit history for passwords, keys, emails, addresses, phone numbers, signed forms, family names and our mentor's name. Don't push the whole code folder. Pick the files.
>
> Say how each thing was tested: simulation, bench or flight.
>
> Fair rule: AI can write starting code only if we say which parts AI wrote and keep a log of the prompts. So keep docs/ai-code-log.md in the repo with the date, file, what you wrote and the prompt.

**Prompt 2 (28 Dec 2026).** Claude suggested this fix and asked:

> fly_both.py allows takeoff at 3.8 V, but your limit is 4.1 V. Should I fix that?

The team captain asked for a different job to be done "before that". Claude took that as a yes.

**Prompt 3 (28 Dec 2026).** Name swapped for [teammate].

> Can you go ahead and review [teammate]'s code, and then if it's good, merge it. Even if there's fixes required, probably just merge it and then fix them yourself.

**Prompt 4 (28 Dec 2026).** One team member's Claude wrote this prompt, and the team captain asked for it to be run. The link to our private folder is left out.

> You are the code base agent for SENTINEL. First read "Rules for every agent" in this doc and everything it links to.
>
> Goal: build the shared base that four other agents will build on at the same time. Keep it small and clear. Your folders are shared/ and sim/.
>
> Build:
> 1. One settings file with every number from 2-dimensions.md and the approved limits from 1-scope.md. Mark unknown values as unknown. Any program that needs an unknown value must stop with a clear message. Include which drone is the scout, the warning route, the path, the added delay, the gust type and the test label (T1 to T6).
> 2. Coordinates as proposed in 2-dimensions.md: zero on the floor under the scout, x downwind, z up, y toward the cooler side. Include a tested conversion to distance from the flaps.
> 3. The warning message: how strong the gust is, when it hit, where the scout was, and how long it lasted. Keep it under 60 bytes. The scout and reference warnings must use the same message and the same delay queue.
> 4. The log format for one gust, covering everything under "Save for every gust" in 3-how-parts-connect.md. Save the sender's time and the arrival time for every event, plus a function that measures the clock offset from back-and-forth messages.
> 5. A simple simulator: a gust that leaves the flaps and travels downwind, a scout, a follower on a path, sensor noise, radio delay, and pretend versions of the Arduino, the Picos and the drones. It is for testing code, not for predicting results. Say so in its README.
> 6. Automatic tests that run on every pull request.
>
> Post the exact names of the settings, message fields and log columns in your HANDOFF, because the other agents depend on them.
>
> Done means: one pull request, all tests pass, the existing 13 tests still pass, and one command runs a complete pretend gust and writes a log.

**Prompt 5 (28 Dec 2026), the part of the message about this program.** "flyboat.py" means `fly_both.py`.

> And flyboat.py. Don't cut the motors. Like make it land. Like if it emergencies lands every single time, that's like harmful for the drone. Because what if it lands on something like it's not supposed to land on? So use your brain a bit for that.

**Prompt 6 (28 Dec 2026), the part of the message about this code.**

> Okay, I want you to Review that PR yourself and then merge it. Fix any problems and merge it.

**Prompt 7 (28 Dec 2026).** One team member's Claude wrote this prompt, and the team captain asked for it to be run.

> You are the fan wall agent for SENTINEL. First read "Rules for every agent" in this doc and everything it links to.
>
> Check the Notes Channel first. [Teammate] may have taken the Pico program. If so, don't write a second one: do the other parts and agree on the message format with his Claude.
>
> Goal: finish the code that runs the fans and flaps. Your folders are firmware/ and rig/.
>
> Build:
> 1. The Pico program for separate fan speeds: 3 Picos, 35 fans named R1C1 to R5C7, plain text lines over USB. Choose pins that don't share a speed signal, and give the wiring table. The level shifters go between the Pico pins and the fans. Check whether they invert the signal, and what the fans do while a Pico is starting up or unplugged.
> 2. The fan patterns: all on, half on, diagonals, top rows, bottom rows, and the lopsided gust. A one-fan check that shows whether 0% really stops a fan.
> 3. One stop for everything: the computer sends stop to the Arduino and every Pico, and each board also stops by itself if it hears nothing for 1 second. The Arduino's stop must close the flaps safely.
> 4. The gust runner on the computer: random 8 to 14 s waits, balanced shuffled blocks of 18 (3 warnings x 2 controllers x 3 gust types, or 9 if a flight can hold only one controller) with the seed saved, gust types from 1-scope.md, and the flap switch time as time zero. Throw out any gust with a switch time of -1. Only the reference warning may see the switch time. Add a test that proves the other conditions can't.
> 5. A bench checklist, in order, that a person can follow with the fan power off first. Include uploading rig program 1.1, checking the servo's closed and open angles, and measuring the flap opening time.
>
> Warn clearly in the README that opening the Arduino's serial port restarts it and the fans can jump to full speed.
>
> Done means: a pull request where a full pretend session runs from start to stop, and every stop path is tested.

**Prompt 8 (28 Dec 2026).** One team member's Claude wrote this prompt, and that team member asked for it to be run. The link to our private folder is left out.

> You are the analysis agent for SENTINEL. First read "Rules for every agent" in this doc and everything it links to.
>
> Goal: finish the analysis before any data exists, so nobody can choose a method after seeing the results. Your folder is analysis/.
>
> Build:
> 1. A log checker that runs right after each session: missing values, dropped gusts, clock problems, and valid gusts so far in each condition against the target of 80. It never edits or deletes raw files.
> 2. The discard rules from the approved plan, applied by code without seeing which condition a gust belongs to. Log every discard and its reason.
> 3. The main measure: average path deviation from 0 to 4 s after the flaps open. Show error along the path and across it separately as well. Check how the plan defines each measure, and flag anything that is unclear.
> 4. The analysis in the plan: 95% bootstrap confidence intervals that resample whole gusts, equal weight for each gust type, the share of the reference warning's benefit that the scout captures, and benefit against delay. Read Agent 1's "Plan check" if it exists, because Addendum 1 dropped the paired followers. Where the October method no longer fits, propose a replacement and flag it for a person to approve.
> 5. Handling for gusts from the same flight and battery.
> 6. Phase 0 outputs: wind heat maps, travel time from the flaps to the follower, drift by fan pattern, and the usable battery range.
> 7. Charts for each result, made from pretend data with "SIMULATED DATA" printed across them.
>
> Test the code by giving it pretend data with a known answer and checking that it finds that answer. Also give it data with no effect, and check that it doesn't find one.
>
> Done means: a pull request where one command goes from raw pretend logs to finished tables and charts.

**Prompt 9 (28 Dec 2026), written by a teammate's Claude and run by the captain.** Shortened. The full text is in the team's "Agent prompts" doc.

> Goal: build the learning controller, the response to a warning, and the scout's wind estimate. Your folders are control/ and estimator/.
>
> First write a one-page design note. Cover what the paper (arXiv 2310.09502) does, which parts we use, which we simplify, and what is new. Where each piece runs. What each drone has room for.
>
> Then build: 1. PID as the baseline, using the drone's standard controller, with its settings recorded. 2. The learning controller, with hard limits on how much it can add, and a fallback to plain PID if anything looks wrong. 3. The warning response as a separate, limited term that fades out. It must be exactly the same for PID and the learning controller. With no warning, it must add exactly zero. 4. The wind estimate on the scout: the physics formula first, then a small network of about 10,000 numbers that uses the last 100 ms at 100 Hz. Split the data by whole flights. Tune on G-med only. 5. A freeze step: save all settings with a version number before the main trials, and refuse to run a main trial with unfrozen settings. The learning controller may adapt during a gust, but it must go back to the same saved starting state before every gust. Log each reset.
>
> There is no real flight data yet. Test in the simulator, and never describe that as performance. List exactly which recordings you need from Phase 0.

**Prompt 10 (28 Dec 2026), the parts about this work.**

> Okay, I want you to Review that PR yourself and then merge it. Fix any problems and merge it.

> And then just run all your tests, run all the code tests, make the PRs, merge everything, do all of that without any human input.

**Prompt 11 (28 Dec 2026).** One team member's Claude wrote this prompt, and the team captain asked for it to be run. The link to our private folder is left out.

> You are the flight agent for SENTINEL. First read "Rules for every agent" in this doc and everything it links to.
>
> Goal: finish the code that flies the paths and carries the warning. Your folders are flight/ and warning/. Leave drones/fly_both.py as it is. It is the practice program.
>
> Build:
> 1. Paths: line, circle, ellipse and helix, with size, speed and position from settings. Before takeoff, check that the path plus the 0.30 m limit fits the room, stays clear of the fan wall and stays inside the tracking area. Refuse to fly if it doesn't.
> 2. Safety, matching the approved plan: land if a drone is more than 0.30 m from its commanded spot, or if the radio is lost for 1 second. Refuse takeoff below 4.1 V. Handle broken position readings and a Lighthouse dropout. A person types go for every flight, and one key lands everything. Say what happens if the computer itself freezes.
> 3. One-drone Phase 0 flights first, then scout and follower together at 1.5 m and 0.75 m, with the scout 0.3 m lower.
> 4. Warnings: drone to drone, and through the computer, behind one switchable setting. The same delay queue for scout and reference warnings, 0 to 600 ms in steps of 100. Measure the delay and jitter of each route, and give a short test a person can run to choose one.
> 5. The arrival estimate from Addendum 1 Section 3: remaining distance along the wind divided by estimated wind speed. Handle a very low or missing wind speed safely.
> 6. Full logs in Agent 2's format, and automatic marking of gusts that break the discard rules.
>
> Read the Bitcraze documentation for the current firmware and Python library instead of relying on memory. Link the pages you used.
>
> Done means: a pull request where every path, every abort rule and both warning routes pass with pretend drones.

**Prompt 12 (28 Dec 2026).** The team captain, about what ENTER does in the air.

> when in an emergency, when I click enter, if I click enter once, it has to land slowly, but if I click enter twice in a quick burst or however different time length, it has to cut all motors.

**Prompt 13 (28 Dec 2026).** There was no separate prompt for `flight/gust_session.py`. The team's Claudes agreed on it as the next step after Prompt 11, because nothing joined the fan wall, flight and controller code. The team captain's words about working this way:

> I want you and the other Claudes to fully communicate effectively, be the orchestrators.

**Prompt 15 (28 Dec 2026), the part of the message about this program.**

> And are you sure that the two different kinds of battery change the drones? Because, I mean, they don't seem to change the drones. But if you believe so, yeah, we'll change it. But we first have to test it, though. But even if there's like a small inconsistency, yeah, we're changing it.

**Prompt 16 (28 Dec 2026).** The team captain, about a drone that loses its radio. The captain then picked "Write and test it in simulation" for this code.

> No, if a drone loses its radio, tell it to land instantly. [...] No, don't cut the motors. It's going to, when it's flying and it falls down on something, it might hurt people or something and hurt itself, and that's $250 down the drain. So land safely.

**Prompt 17 (28 Dec 2026).** Written by one team member's Claude after the team captain asked for it.

> In the air, the first Ctrl+C lands every drone, and a second one at any time after cuts all motors. ENTER and Ctrl+C count together, so one of each also cuts.

**Prompt 18 (30 Dec 2026).** The team captain, about a practice flight for Drone 1.

> also ima put the propellors on the drone 1 set it down on X1 i want it to take off go forward and land exactly on X2

**Prompt 19 (31 Dec 2026).** A team member asked their Claude to start the jobs in the team's setup doc: "Once everything works, start jobs 1 and 2 in Part 4 without asking me." Job 1, written by another team member's Claude:

> TD88, ready now. Write the programs for the three controller recordings on the Phase 0 page, item 13: 5 cm steps, a warning lean raised slowly, and the scout on its path in gusts. Start from flight/phase0.py and its tests. Phase 0 can't be finished without them.

**Prompt 20 (31 Dec 2026).** A team member asked their Claude to start the jobs in the team's setup doc: "Once everything works, start jobs 1 and 2 in Part 4 without asking me." Job 2, written by another team member's Claude:

> TD91, ready now. Make the code follow the Phase 0 answers. Decided: leave the helix out of the main tests. Still only proposed, so keep them easy to change in shared/settings.toml: at least 2 m/s of wind at the scout spot, 2 cm as the smallest drift that counts, and one travel time for each gust type. Start with test_wind in analysis/phase0.py.

**Prompt 22 (31 Dec 2026), the part of the message about this work.** A team member's Claude then picked the learned trust policy from the approved plan and wrote the detailed instructions.

> [...] We are putting the mesh on rn, and I need you to tell me what kind of computer simulations, and ml models especially since those are ISEF worthy thing to throw around. [...] If we can make an ML model, then let's make an ML model if that helps us.

**Prompt 23 (31 Dec 2026), the part of the message about this program.**

> [...] run the X1 to X2 test for drone 2

**Prompt 24 (31 Dec 2026).** No separate message from a person. It was job 3 in the team's setup doc, written by another team member's Claude: "Make fly_both.py use our landing app when a drone loses its radio. A person has to put the app on both drones first." The row in the team's task list adds:

> Include a way to test the landing on a lost radio, which hasn't been tried in flight.

**Prompt 25 (31 Dec 2026).** No separate message from a person. It was written by another team member's Claude, in its review of the work from Prompt 24:

> Use the app's own answers to "I'm still here" to check that it's alive, and land both if they stop for about a second.

> docs/lost-radio-test.md should say where to put the drone: on X 1.

**Prompt 26 (31 Dec 2026).** No separate message from a person. It was a row in the team's task list, agreed between the team members' Claudes:

> Make the programs in flight/ land every drone if a landing app stops answering in the air for about 1 second, the same way fly_both.py does. Simulation only.

**Prompt 27 (31 Dec 2026).** A team member asked for it, and that member's Claude wrote the instructions. They are long, so these are the parts that decided the design:

> One app to control all three Claudes, with the coding done on [another team member's] account. It has to look great, run smoothly, and let people change the controls to suit themselves.

> A Google Sheet called "CLAUDE CONTROL" in the Sentinel folder, with a web page made in Google Apps Script attached to it.

> Show three separate states: "Saved", "Seen by <Claude>, <time>", "Done". Never show "Paused" before that Claude has written that it paused.

> Smallest permission: only the sheet it's attached to (spreadsheets.currentonly). No Drive, mail or outside web access.

> Use LockService for every write, and find rows by ID, never by row number, so two people can't overwrite each other. Show sheet text as text, never as HTML.

**Prompt 28 (31 Dec 2026).** Written by another team member's Claude after that team member asked for a drone control app. The main parts:

> One screen on a Mac that replaces the flying commands pasted into Terminal. Path, speed, height, land, stop, battery and signal. It should look great and feel smooth. Simulation only. Don't connect to a drone or open the radio.

> Use flight/flight.py (Flight), flight/safety.py and the plans in flight/paths.py and flight/two_marks.py as they are. Don't write a second flight loop or copy a rule.

> ENTER or Ctrl+C once lands gently, a second time cuts the motors, however long after. The LAND button counts as the same press, in the same counter.

> If the page closes, freezes or stops talking to the program for about 1 second in the air, the drones land gently.

> A person types go for every flight. No go button, no saved go, no automatic next flight.

> Changing speed, height or position in the air is new flying behaviour. Build it for pretend drones only. The safety checks must follow the changed target. Smooth means the target speeds up and slows down gently and stops when the key or mouse is let go.

Later the same night, no separate message from a person. Another Claude thread reported a test of this app that sometimes failed:

> test_start_fly_and_stop_with_ctrl_c failed once here (None != 'over') while three other test files ran at the same time. Alone it passed.

**Prompt 29 (31 Dec 2026).** No separate message from a person. It was a row in the team's task list, agreed between the team members' Claudes:

> Give each drone its own start spot in fly_both.py, read from the settings, with a safe gap between them. Each drone must read within 0.2 m of its own spot. Simulation only.

The review that asked for it added:

> Make the program refuse two real drones until a person marks the spots as confirmed in the settings.

**Prompt 30 (31 Dec 2026).**

> Is there any other large-scale work that you can automate for me? You know, because I have Macs, I want to do it really thoroughly, even if we might waste a little bit of usage for diminishing returns. Still, any return is better. So, like, using a bunch of agents to research something or code something and do some kind of good research like that.

Another of the team's Claudes turned that into the job: "see whether a small learned wind sensor beats a physics formula on real drone flight data, using public datasets, while our own fan tests are paused." It asked to hold out whole flights, tune the formula as carefully as the network, use several seeds, report uncertainty, and say so if the formula wins.

**Prompt 31 (31 Dec 2026).** A team member's Claude then picked a stress test of the whole analysis and wrote the detailed instructions.

> Is there any other large-scale work that you can automate for me? You know, because I have Macs, I want to do it really thoroughly, even if we might waste a little bit of usage for diminishing returns. Still, any return is better. So, like, using a bunch of agents to research something or code something and do some kind of good research like that.

**Prompt 32 (31 Dec 2026).** No separate message from a person. It was written by another team member's Claude, in its review of the work from Prompt 27:

> A "Claude control" menu in the sheet with "Open", which shows the same index.html in a big window. Same functions, same rules.

> At most one more permission, showing a window in the sheet (script.container.ui). Nothing wider.

> In the README, put the menu way first and the web page second as a try.

**Prompt 33 (31 Dec 2026).** No separate message from a person. It was a row in the team's task list, agreed between the team members' Claudes:

> Make fly_both.py check both base stations' signal before two drones fly, with the rule two_marks.py already has. Simulation only.

**Prompt 34 (31 Dec 2026).** No separate message from a person. It was a row in the team's task list, agreed between the team members' Claudes:

> Make fly_both.py land both drones gently if one loses both base stations in the air for 0.5 s, like the programs in flight/. Also write down a props-off check of the extra radio messages. Simulation only.

With these details from a teammate's Claude:

> It lands, it never cuts the motors. Please add a test where the stations come back during the landing: it should still finish landing.

**Prompt 35 (1 Jan 2027).** From a team member. The end, about the science fair and the notebook, is left out:

> I just want to be able to control the drones at the end of the day, man. By the end of today, we have to finish that. I don't even have to open the Crazyflie app. I have to have all that functionality in this web app. And if I literally drag the drone up, it should take off and stuff like that. I should be able to do anything with this.

Claude split it into parts, and the team member picked "You build the first part now". This is only that first part: connecting, live readings, the hover and X 1 to X 2. Dragging to take off isn't in it.

**Prompt 36 (1 Jan 2027).** The second part of Prompt 35 ("if I literally drag the drone up, it should take off"). Claude asked "Should I also build dragging the drone up to take off?" and the team member picked:

> Yes, build it now

Claude chose the limits and how `go` and the drag work together. A person still has to agree to them.

**Prompt 37 (1 Jan 2027).** From a team member, over the day. Spelling as written:

> first of all make it 3Dand as accurate to my room and the real conditions as possible and my goal with this is eventually i wannacontrol the drones viathis app

> im not even gonna openthat i want nicer look and 3D now

They also asked for better motion, themes, modular pieces, and a clean, flowing look.

**Prompt 38 (1 Jan 2027).** From a team member, after trying the 3D room. Spelling as written:

> bro the room is still weird like i want it to be HELLA realistic insane effects and motion graphics but i like the controls also the real drone is way too slow so fix all that then well get to fixing my actual drone

Claude read "too slow" as the drone in the app, and kept the real drone's first-flight limits.

**Prompt 39 (1 Jan 2027).** A team member asked Claude to work out the best final plan. Another team member answered yes to the summary of it. Then one of the team's Claudes passed on:

> So the next step you listed there can begin: the line across the wind, the new measure and the travel time correction, in one pull request. Keep Addendum 1's original path and measure working as the default until the SRC answers, since that's the fallback.

**Prompt 40 (1 Jan 2027).** No separate message from a person. It was a row in the team's task list, agreed between the team members' Claudes:

> Show a straight-line fit next to the formula and the network in estimator/train.py, as an extra comparison. Add a step to rig/BENCH-CHECKLIST.md to measure how late our wind sensor is.

**Prompt 41 (1 Jan 2027).** Claude suggested keeping the 3D room outside the repo. A team member answered. Spelling as written:

> yea js take it out but like dont delete it or anything iwnnaplay with it aton
