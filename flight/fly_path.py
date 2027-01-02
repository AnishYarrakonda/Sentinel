"""Flies one or two drones along a path in still air. The fans stay off.

    python -m flight.fly_path --pretend                    try it with no hardware
    python -m flight.fly_path                              practice, the follower alone
    python -m flight.fly_path --drones both                practice, both drones
    python -m flight.fly_path --phase0 path --drones both  a Phase 0 flight that counts
    python -m flight.fly_path --phase0 steps               5 cm steps, see flight/steps.py

Nothing takes off until a person types go. In the air:
    ENTER or Ctrl+C once   lands every drone gently
    ENTER or Ctrl+C twice  cuts every motor, so the drones drop. Any time after the first
                           press counts, and one of each counts as two
"""

import argparse
import queue
import signal
import sys
import threading
import time

from flight.flight import Flight, ctrl_c_lands, run
from flight.paths import make_plans
from flight.room_check import room_problems
from flight.steps import StepFlight, step_plans
from shared.coordinates import follower_spot, scout_spot
from shared.gust_log import RunLog, next_run_name
from shared.settings import PATHS, SettingUnknown, SettingWrong, check_src_allows, load

ROLES = {'one': ['follower'], 'follower': ['follower'], 'scout': ['scout'],
         'both': ['scout', 'follower']}


def say(text):
    """Print, but never fail. The terminal may be gone while the drones are in the air."""
    try:
        print(text, flush=True)
    except (OSError, ValueError):
        pass


class Keyboard:
    """Lines someone typed, without ever waiting for them. None means it was disconnected."""

    def __init__(self, stream=None):
        self.lines = queue.SimpleQueue()
        self.stream = stream or sys.stdin
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.stream:
                self.lines.put(line)
        except (OSError, ValueError):
            pass
        self.lines.put(None)

    def __call__(self):
        lines = []
        while not self.lines.empty():
            lines.append(self.lines.get())
        return lines


def choose_settings(args):
    if args.pretend:
        from sim.run_gust import sim_settings
        # Only in this pretend copy, so calibration day can be rehearsed.
        settings = sim_settings({'flight.phase_0_page_approved': True} if args.phase0 else {})
    else:
        settings = load()
    changes = {'run.fan_percent': 0, 'run.fan_pattern': 'all_on'}      # still air
    for name, value in (('run.path', args.path), ('run.spacing', args.spacing),
                        ('run.scout_battery_id', args.scout_battery),
                        ('run.follower_battery_id', args.follower_battery)):
        if value is not None:
            changes[name] = value
    settings = settings.changed(changes)
    if not args.pretend:
        check_src_allows(settings)
    if args.phase0:
        if not settings.get('flight.phase_0_page_approved'):
            raise SettingWrong('The Phase 0 page is not approved yet, so this flight can not '
                               'count. Leave out --phase0 for a practice flight.')
        for role in ROLES[args.drones]:
            settings.get('run.%s_battery_id' % role)
    return settings


def label_for(args):
    if args.pretend:
        return 'SIM-Phase0-' + args.phase0 if args.phase0 else 'SIM-path'
    return 'Phase0-' + args.phase0 if args.phase0 else 'Practice-path'


def pretend_links(settings, plans):
    from flight.pretend import PretendDrone, PretendTime
    world = PretendTime()
    links = {role: PretendDrone(world, 'Pretend ' + role, plan.floor_spot, motion=settings)
             for role, plan in plans.items()}
    return links, world.now_us, world.sleep


def real_links(settings, plans):
    from flight.radio_drone import RadioDrone, address_for, start_radio
    began = time.monotonic_ns()

    def now_us():
        return (time.monotonic_ns() - began) // 1000
    start_radio()
    links = {}
    for role in plans:
        name = settings.get('run.%s_drone' % role)
        links[role] = RadioDrone(name, address_for(settings, name), now_us)
    return links, now_us, time.sleep


def ask_to_fly(flight, sleep, keys):
    """Check everything, then wait for a person to type go. True means take off now."""
    held, now_us = [], flight.now_us
    listen_us = flight.settings.get('flight.listen_s') * 1e6
    say('Checking that everything is steady. Keep the drones still.')
    end = now_us() + listen_us + 1e6
    run(flight, lambda: now_us() >= end, sleep)
    problems = flight.problems_before_takeoff(listen_us)
    if problems:
        say('NOT FLYING:')
        for problem in problems:
            say('  ' + problem)
        return False
    keys()                          # forget anything typed before the question
    say('Everything looks steady. Safety glasses on, supervisor here, everyone clear?')
    say('Type go to fly.')
    say("ENTER or Ctrl+C once: land. Twice: cut the motors (they drop). Don't hold it down.")
    if hasattr(keys, 'asked'):
        keys.asked()

    def answered():
        held.extend(keys())
        return bool(held)
    run(flight, answered, sleep)
    if held[0] is None or held[0].strip().lower() != 'go' or len(held) > 1:
        say('Not flying.')
        return False
    problems = flight.problems_before_takeoff(listen_us)      # it may have changed since
    if problems:
        say('NOT FLYING: ' + '; '.join(problems))
    return not problems


def fly(settings, plans, links, now_us, sleep, keys, log=None, kind=Flight):
    """Check, wait for go, fly, log. Returns the Flight, or None if nothing took off."""
    flight = kind(settings, links, plans, now_us, say, lambda: keys() if flight.flying else [],
                  log)
    with ctrl_c_lands(flight):
        if not ask_to_fly(flight, sleep, keys):
            return None
        flight.take_off()
        say('Flying.')
        run(flight, sleep=sleep)
    return flight


def mark_counted_laps(flight, laps):
    """In a flight that counts, leave out the first lap and the last one: the drone speeds up
    and slows down in them. Marked the same way as laps in steady wind."""
    d = flight.drones['follower']
    begin = d.plan.second_lap_s()
    for name, at_s in (('counted_laps_start', begin),
                       ('counted_laps_end', begin + laps * d.plan.path.lap_seconds)):
        if flight.stopped_early is None:
            flight.event(name, d, None, flight.took_off_us + round(at_s * 1e6), '%d laps' % laps)
    mark_stopped(flight)


def mark_stopped(flight):
    if flight.stopped_early:        # the analysis calls a run with this unsafe
        flight.event('stopped_early', 'computer', None, flight.now_us(), flight.stopped_early)


class PretendKeys:
    """Types go by itself. Only for pretend drones."""

    def __init__(self):
        self.lines = []

    def asked(self):
        self.lines.append('go\n')

    def __call__(self):
        lines, self.lines = self.lines, []
        return lines


def main(words=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--pretend', action='store_true', help='use pretend drones')
    parser.add_argument('--drones', choices=list(ROLES), default='one',
                        help='one is the follower alone')
    parser.add_argument('--phase0', choices=['path', 'steps'],
                        help='this flight counts. Only after the Phase 0 page is approved. steps: '
                             'hover, with 5 cm steps back and forth')
    parser.add_argument('--path', choices=PATHS)
    parser.add_argument('--spacing', choices=['main', 'near'])
    parser.add_argument('--laps', type=int)
    parser.add_argument('--scout-battery', help="the label on the scout's battery")
    parser.add_argument('--follower-battery', help="the label on the follower's battery")
    parser.add_argument('--out', default='flight_logs', help='folder for the logs')
    args = parser.parse_args(words)
    steps = args.phase0 == 'steps'
    if steps and (args.path or args.laps is not None or ROLES[args.drones] != ['follower']):
        parser.error('--phase0 steps is the follower alone, hovering. Leave out --path, --laps and '
                     '--drones')

    links = {}
    try:
        settings = choose_settings(args)
        laps = settings.get('phase0_flight.steps' if steps else 'flight.laps') \
            if args.laps is None else args.laps
        if laps < 1:
            raise SettingWrong('--laps has to be at least 1')
        counted = laps
        if args.phase0 and not steps:
            laps += 2           # one to speed up in and one to slow down in
        plans = step_plans(settings, laps) if steps else None
        spots = {'scout': scout_spot(settings), 'follower': follower_spot(settings)}
        plans = plans or make_plans(settings, {role: spots[role] for role in ROLES[args.drones]},
                                    laps)
        problems = room_problems(settings, plans)
        longest = max(plan.end_s for plan in plans.values())
        if longest > settings.get('flight.max_flight_s'):
            problems.append('%d laps take %.0f s, longer than flight.max_flight_s'
                            % (laps, longest))
        if problems:
            say("NOT FLYING. This path doesn't fit:")
            for problem in problems:
                say('  ' + problem)
            return 1
        say('Hovering, %d steps of %g cm and back, about %.0f seconds.' % (
            laps, 100 * settings.get('phase0_flight.step_m'), longest) if steps else
            '%s, %d laps%s, about %.0f seconds.' % (
            settings.get('run.path'), laps, ', the middle %d count' % counted if args.phase0
            else '', longest))
        if args.pretend:
            say('PRETEND DRONES. This only tests code. It is not a result.')
            links, now_us, sleep = pretend_links(settings, plans)
            keys = PretendKeys()
        else:
            if not args.phase0:
                say('PRACTICE. This flight does not count as data.')
            links, now_us, sleep = real_links(settings, plans)
            keys = Keyboard()
            if hasattr(signal, 'SIGHUP'):      # a closed window should land, not drop
                signal.signal(signal.SIGHUP, signal.SIG_IGN)
            for link in links.values():
                say('Connecting to %s...' % link.name)
                if not link.connect(settings.get('logging.drone_rate_hz')):
                    say('%s is not answering. Is it on?' % link.name)
                    return 1
        name = next_run_name(args.out, label_for(args))
        with RunLog(args.out, name, settings) as log:
            flight = fly(settings, plans, links, now_us, sleep, keys, log,
                         StepFlight if steps else Flight)
            if flight:
                if steps:
                    mark_stopped(flight)
                elif args.phase0 and 'follower' in flight.drones:
                    mark_counted_laps(flight, counted)
                flight.write()
                flight.write_clocks()
        if not flight:
            return 1
        say('Saved in %s' % log.folder)
        say('Ended early: %s' % flight.stopped_early if flight.stopped_early else 'Flew it all.')
        if not args.pretend:
            say('The motors are locked. Turn each drone off and on before the next flight.')
        return 1 if flight.stopped_early else 0
    except (SettingUnknown, SettingWrong) as why:
        say(str(why))
        return 1
    finally:
        if not args.pretend:
            for link in links.values():
                link.close()


if __name__ == '__main__':
    raise SystemExit(main())
