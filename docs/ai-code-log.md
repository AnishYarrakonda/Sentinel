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
| 28 Dec 2026 | `drones/fly_both.py`, `tests/test_fly_both.py`, `README.md` | Changed by Claude: lands gently instead of cutting the motors when something goes wrong, lands at 0.3 m of drift instead of cutting at 0.5 m, and one drone's lost radio no longer makes the other one drop. 13 more tests | Prompt 5 below |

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

**Prompt 5 (28 Dec 2026), the part of the message about this program.** "flyboat.py" means `fly_both.py`.

> And flyboat.py. Don't cut the motors. Like make it land. Like if it emergencies lands every single time, that's like harmful for the drone. Because what if it lands on something like it's not supposed to land on? So use your brain a bit for that.
