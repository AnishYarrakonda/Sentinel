"""Runs a gust session.

    python -m rig.run                      a pretend session. Nothing moves
    python -m rig.run --gusts 18
    python -m rig.run --real --plan gust_plans/rehearsal.json

--real moves the real fans and flaps, with no drones. It asks a person to type
go first, and it refuses while the fan wall is on its safety hold. Sessions
with drones start from the program in flight/, which uses the same GustRunner.
"""

import argparse
import os
import tempfile

from shared.gust_log import RunLog, next_run_name
from shared.settings import SettingUnknown, SettingWrong, load
from rig.boards import ARDUINO, Rig, StopNow
from rig.plan import GustPlan, make_plan
from rig.session import GustRunner, NoDrones, check_before_start

ASK_BEFORE = """
SAFETY. Read this out loud:
  - Our Designated Supervisor is here, and everyone has safety glasses on.
  - Nobody is near the fans or the flaps. The rear mesh guard is on.
  - One person stands at the fan power switch the whole time.
  - The boards are running now, so this is the moment to turn the FAN POWER ON.
Press ENTER at any time to stop everything.
"""


def report(reason, missing, good):
    print('Session over: %s. %d good gusts.' % (reason, good))
    if missing:
        print('DANGER: the %s did not confirm the stop. TURN THE FAN POWER SWITCH OFF NOW.'
              % ' and the '.join(missing))
    else:
        print('Every board confirmed: fans at 0 percent, flaps closed.')


def names_needed(settings):
    if settings.get('fans.speed_from') == 'hubs':
        return [ARDUINO]
    return [ARDUINO] + ['pico %d' % n for n in range(1, settings.get('picos.count') + 1)]


def person_says(words, question, ask=input):
    """Only the exact words count."""
    try:
        return ask(question).strip().lower() == words
    except (EOFError, KeyboardInterrupt):    # nobody is there to answer
        return False


def pretend_session(settings, gusts, out, blocks=1, kind='main', plan=None):
    from rig.pretend import PretendFlight, PretendRig
    pretend = PretendRig(settings)
    flight = PretendFlight(pretend.world)
    if plan is None:
        file = os.path.join(tempfile.mkdtemp(), 'plan.json')
        plan = GustPlan.create(file, make_plan(settings, kind, blocks, used_for='pretend'))
    with RunLog(out, next_run_name(out, 'SIM-' + kind.replace('_', '-')), settings) as log:
        runner = GustRunner(settings, pretend.rig, pretend.world, flight, log, plan, True)
        reason, missing = runner.run(gusts)
    return runner, reason, missing, pretend, flight, log.folder


def real_session(settings, gusts, out, plan_file):
    plan, flight = GustPlan(plan_file), NoDrones()
    check_before_start(settings, plan, flight, simulated=False)
    from rig.real_ports import RealTime, connect
    print('Opening the USB ports restarts the Arduino, and the fans can jump to full speed.')
    if not person_says('off', 'Is the FAN POWER OFF? Type off: '):
        raise SystemExit('Stopped. Turn the fan power off first.')
    time = RealTime()
    rig = Rig(settings, time)
    runner = None
    reason, missing = 'stopped before the start', []
    try:
        try:
            connect(settings, rig, time, names_needed(settings))
            print(ASK_BEFORE)
            if person_says('go', 'Everyone clear? Type go: '):
                time.on_typed = rig.person_stops
                with RunLog(out, next_run_name(out, 'rehearsal'), settings) as log:
                    runner = GustRunner(settings, rig, time, flight, log, plan, False)
                    reason, missing = runner.run(gusts)
            else:
                missing = rig.stop_everything()
        except StopNow as why:
            reason, missing = str(why), rig.stop_everything()
        report(reason, missing, runner.good if runner else 0)
        print('Turn the FAN POWER OFF now, before anyone unplugs a USB cable.')
    finally:
        for port in time.ports:
            port.close()


def main(words=None):
    parser = argparse.ArgumentParser(description='Run a gust session. Pretend unless --real.')
    parser.add_argument('--gusts', type=int, default=18, help='how many good gusts to do')
    parser.add_argument('--kind', default='main', help='main, main_with_delays or spacing')
    parser.add_argument('--out', help='folder for the logs')
    parser.add_argument('--real', action='store_true', help='REAL fans and flaps, no drones')
    parser.add_argument('--plan', help='a plan file made with rig.plan, needed with --real')
    args = parser.parse_args(words)
    try:
        if args.real:
            if not args.plan:
                parser.error('--real needs --plan')
            real_session(load(), args.gusts, args.out or 'rig_runs', args.plan)
            return
        from rig.pretend import sim_settings
        blocks = args.gusts      # always enough
        runner, reason, missing, _, _, folder = pretend_session(
            sim_settings({'wind_sensor.kind': 'rev_p'}), args.gusts, args.out or 'sim_runs', blocks, args.kind)
        print('SIMULATED SESSION. Nothing moved, and its numbers are not a result.')
        report(reason, missing, runner.good)
        print('Log written to ' + folder)
    except (SettingUnknown, SettingWrong) as why:
        raise SystemExit(str(why))


if __name__ == '__main__':
    main()
