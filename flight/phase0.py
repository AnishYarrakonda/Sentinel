"""Phase 0 flights in front of the fans: one drone on plain PID.

    python -m flight.phase0 path --path circle --speed low      laps in steady wind (steps 4, 6)
    python -m flight.phase0 path --path circle --pattern half_on --speed medium
    python -m flight.phase0 battery                             hovers through gusts until the
                                                                battery is low (step 3)
    python -m flight.phase0 lean --path circle                  the strongest gusts, to check
                                                                how far the drone leans
    python -m flight.phase0 spread --path circle                40 G-med gusts on the path
    python -m flight.phase0 order --speed low                   the shuffled order for one speed
    python -m flight.phase0 brace --path circle --early 150     G-med gusts with the reference
                                                                warning. The lean it causes goes
                                                                up in small steps from 0
    python -m flight.phase0 scout --path line                   the SCOUT alone on its path, with
                                                                the wind sensor beside it

All but scout fly the follower alone, and all but brace fly with no warning. brace and scout are
two of the three controller recordings on the page (item 13). The third, 5 cm steps in still
air, is python -m flight.fly_path --phase0 steps.

Without --real nothing moves. Paths in still air are in flight/fly_path.py, and the wind
sensor without drones is in rig/wind_map.py and rig/gust_map.py.

A real flight refuses to start while the fan wall is on its safety hold, before the Phase 0
page is approved, or while any number it needs is unknown. The drone always takes off and
lands with the flaps closed. The fans start once it is on its path.
"""

import argparse
import math
import random

from flight.flight import Flight, ctrl_c_lands
from flight.fly_path import PretendKeys, ask_to_fly, say
from flight.gust_session import (LOOK_US, check_all, drone_plans, pid_problems, pretend_links,
                                 report as report_gusts, session, with_real_hardware)
from flight.paths import Plan
from flight.room_check import room_problems
from rig.boards import ARDUINO, StopNow
from rig.plan import OneKind
from rig.wind_map import SPEEDS, check_before_start, speeds_for
from rig.wind_sensor import sensor_spot
from shared.clocks import ClockMatch
from shared.coordinates import follower_spot
from shared.gust_log import RunLog, next_run_name
from shared.settings import SettingUnknown, SettingWrong, load

ALONE = ('follower',)
PATHS = ('line', 'circle', 'ellipse', 'helix')
GUSTS = {'battery': ['G-med'], 'lean': ['G-fast', 'G-slow', 'G-asym'], 'spread': ['G-med'],
         'brace': ['G-med'], 'scout': ['G-med']}


def roles_for(what):
    return ('scout',) if what == 'scout' else ALONE


# ---------- laps in steady wind ----------

def check_steady(settings, plans, laps, simulated):
    check_before_start(settings, simulated)
    settings.get('run.follower_battery_id')
    if laps < 1:
        raise SettingWrong('--laps has to be at least 1')
    problems = room_problems(settings, plans)
    if problems:
        raise SettingWrong("This path doesn't fit. " + '. '.join(problems))
    plan = plans['follower']
    # One lap to wait for the start of a lap, and one to finish the last one.
    needed = (plan.end_s if plan.laps else plan.path_start_s) + (laps + 2) * plan.path.lap_seconds
    needed += settings.get('wind_map.air_settle_s') + settings.get('fans.settle_s') + 10
    if needed > settings.get('flight.max_flight_s'):
        raise SettingWrong('%d laps take about %.0f s, longer than flight.max_flight_s'
                           % (laps, needed))


def steady_laps(settings, rig, time, links, plans, log, keys, start, laps):
    """One flight. Returns (why it ended, boards that did not confirm the stop, laps, flight).

    Only the laps between counted_laps_start and counted_laps_end were flown in steady wind.
    """
    flight = Flight(settings, links, plans, lambda: time.now_us, say,
                    lambda: keys() if flight.flying else [], log)
    flight.more_checks.append(lambda: pid_problems(settings, links))
    reason, done = 'nobody typed go, or a check failed', 0

    def wait(until):
        while not until():
            if flight.stopped_early or flight.over:
                raise StopNow('the drone had to land')
            time.run_for(LOOK_US)

    def wait_until(when_us):
        while time.now_us < when_us:
            if not flight.all_on_path():
                raise StopNow('the drone had to land')
            time.run_for(min(LOOK_US, max(1, round(when_us - time.now_us))))

    def mark(name, when_us, detail=None):
        flight.event(name, flight.drones['follower'], None, round(when_us), detail)

    with ctrl_c_lands(flight):
        try:
            if ask_to_fly(flight, lambda seconds: time.run_for(seconds * 1e6), keys):
                flight.take_off()
                start(flight)
                say('Flying. The fans start once the drone is on its path.')
                wait(flight.all_on_path)
                clock = ClockMatch(settings.get('arduino.clock_wraps_at_us'))
                rig.start_watching()
                for _ in range(2):      # so the log can match the two clocks, like in every run
                    log.write('clocks', rig.ask_time(clock))
                    wait_until(time.now_us + 1_100_000)
                rig.tell(ARDUINO, 'o')
                rig.set_fans(speeds_for(settings))
                limit = time.now_us + settings.get('fans.steady_timeout_s') * 1e6
                while not rig.fans_steady():
                    if time.now_us > limit:
                        raise StopNow('the fans did not get steady')
                    wait_until(time.now_us + LOOK_US)
                wait_until(time.now_us + settings.get('wind_map.air_settle_s') * 1e6)
                plan = plans['follower']
                begin = time.now_us + 1e6 * plan.seconds_to_lap_start(flight.seconds())
                wait_until(begin)
                mark('counted_laps_start', begin, '%d laps' % laps)
                say('The wind is steady. Counting %d laps.' % laps)
                for done in range(1, laps + 1):
                    wait_until(begin + 1e6 * done * plan.path.lap_seconds)
                mark('counted_laps_end', begin + 1e6 * laps * plan.path.lap_seconds)
                reason = 'finished'
        except StopNow as why:
            reason = flight.stopped_early or str(why)
        except KeyboardInterrupt:       # only before takeoff. In the air it lands the drone
            reason = 'someone pressed Ctrl+C'
        except Exception as why:
            reason = 'a mistake in our code: %r' % why
        finally:
            missing = rig.stop_everything()
            if flight.flying:
                flight.finish() if reason == 'finished' else flight.land(reason)
            while flight.flying:
                try:
                    time.run_for(LOOK_US)
                except Exception:
                    pass                # the rig is stopped. Nothing may keep the drone up
            if flight.stopped_early:    # the analysis calls a run with this unsafe
                flight.event('stopped_early', 'computer', None, time.now_us,
                             flight.stopped_early)
            flight.write()
            flight.write_clocks()
    return reason, missing, done if reason == 'finished' else 0, flight


def report_laps(reason, missing, laps, flight):
    say('Flight over: %s. %d laps in steady wind.' % (reason, laps))
    if missing:
        say('DANGER: the %s did not confirm the stop. TURN THE FAN POWER SWITCH OFF NOW.'
            % ' and the '.join(missing))
    if flight.stopped_early:
        say('The drone landed early: %s' % flight.stopped_early)


# ---------- gusts ----------

def plans_for(settings, what):
    if what == 'battery':
        return {'follower': Plan(settings, follower_spot(settings), None, moves=False)}
    return drone_plans(settings, roles_for(what))


def gust_plan(settings, what, count, used_for, done=0):
    """The gusts of one kind of recording. done: good gusts that an earlier flight already did."""
    seed = settings.get('run.random_seed')
    if what != 'brace':
        return OneKind(GUSTS[what], count, seed, used_for)
    leans, most = (settings.get(name) for name in ('phase0_flight.brace_leans_deg',
                                                   'warning_response.max_lean_deg'))
    if leans[:1] != [0] or any(b <= a for a, b in zip(leans, leans[1:])) or leans[-1] > most:
        raise SettingWrong('phase0_flight.brace_leans_deg has to start at 0, only go up, and stay '
                           'at or under warning_response.max_lean_deg (%g)' % most)
    plan = OneKind(GUSTS[what], count * len(leans), seed, used_for, test='T3')
    for n, gust in enumerate(plan.gusts):       # never shuffled: a big lean comes after a small one
        gust['warning_lean_deg'] = leans[n // count]
        gust['block_number'] = n // count + 1
    if not 0 <= done < len(plan.gusts):
        raise SettingWrong('--done has to be from 0 to %d' % (len(plan.gusts) - 1))
    plan.done = done
    return plan


def sensor_gap_m(settings):
    """How close the edge of the scout comes to the wind sensor if it flies its path perfectly."""
    plan, sensor = drone_plans(settings, ('scout',))['scout'], sensor_spot(settings)
    half = math.hypot(settings.get('drone_body.width_m'), settings.get('drone_body.length_m')) / 2
    lap = plan.path.lap_seconds
    return min(math.dist(plan.path.spot(lap * (1 + n / 200), 3)[:2], sensor[:2])
               for n in range(200)) - half


def check_recording(settings, what, simulated):
    if what == 'brace' and settings.get('run.warning_route') != 'computer':
        raise SettingWrong('The follower flies alone here, so its warning can only come from the '
                           'computer. run.warning_route is %r.' % settings.get('run.warning_route'))
    if what == 'brace':
        settings.get('warning_response.start_early_ms')
        if not settings.get('gusts.G-med.reference_strength_m_s') > 0:
            raise SettingWrong('gusts.G-med.reference_strength_m_s has to be above 0')
    if what == 'scout':
        if settings.get('wind_sensor.spot') != 'beside_scout':
            raise SettingWrong('This recording compares the scout with the wind sensor, so '
                               'wind_sensor.spot has to be "beside_scout".')
        gap, wanted = sensor_gap_m(settings), settings.get('flight_area.min_gap_to_things_m')
        words = ('On a perfect %s the edge of the scout comes within %.2f m of the wind sensor. It '
                 'should be at least %.2f m' % (settings.get('run.path'), gap, wanted))
        if gap < wanted and not simulated:
            raise SettingWrong(words + '. Pick another path, or ask the team where the sensor goes.')
        if gap < wanted:
            say('WARNING: %s, so a real flight would refuse.' % words)


def lean_in_words(settings, flight, rows):
    """The most lean the controller asked for, for each gust type or warning lean."""
    limit, words = settings.get('phase0_flight.lean_ok_deg'), []
    for gust_type, lean in sorted(rows.items()):
        words.append('%s: asked for up to %.1f degrees%s' % (
            gust_type, lean, '. ABOVE %g, SO USE A LOWER FAN SPEED' % limit
            if lean > limit else ''))
    return words


def watch_lean(flight, runner_plan, rows):
    """Keep the largest lean of each gust type, from the moment its flaps may open. With a
    warning lean, of each warning lean."""
    before = flight.on_reading

    def look(role, row):
        gust = runner_plan.next()
        if gust and flight.all_on_path():
            lean = max(abs(row['command_roll_deg']), abs(row['command_pitch_deg']))
            name = ('Warning lean %g degrees' % gust['warning_lean_deg']
                    if 'warning_lean_deg' in gust else gust['gust_type'])
            rows[name] = max(rows.get(name, 0.0), lean)
        if before:
            before(role, row)
    flight.on_reading = look


# ---------- the command ----------

def choose_settings(args):
    if args.real:
        settings = load()
    else:
        from rig.pretend import sim_settings
        settings = sim_settings({'flight.phase_0_page_approved': True,
                                 'wind_sensor.kind': 'rev_p', 'run.purpose': 'calibration'})
    percent = args.percent
    if args.speed:
        percent = settings.get('wind_map.low_medium_high_percent')[SPEEDS.index(args.speed)]
    changes = {'run.test': 'T1', 'run.gust_type': 'G-med', 'run.spacing': 'main',
               'run.added_delay_ms': 0, 'run.scout_battery_id': 'not flying',
               'run.path': args.path, 'run.fan_percent': percent,
               'run.fan_pattern': args.pattern or 'all_on',
               'run.follower_battery_id': args.battery}
    if args.what == 'brace':
        changes |= {'run.test': 'T3', 'warning_response.start_early_ms': args.early}
    if args.what == 'scout':
        changes |= {'run.scout_battery_id': args.battery, 'run.scout_moves': True,
                    'run.follower_battery_id': 'not flying'}
    if args.what == 'battery':
        changes['flight.max_flight_s'] = settings.get('phase0_flight.battery_max_flight_s')
    if args.real:          # so the random waits differ from flight to flight. It is in the log
        changes['run.random_seed'] = random.SystemRandom().randrange(1, 1_000_000)
    return settings.changed({name: value for name, value in changes.items() if value is not None})


def check_gusts(settings, plan, what, simulated):
    if not simulated and settings.get('run.purpose') != 'calibration':
        raise SettingWrong('This is a calibration run, but run.purpose is %r.'
                           % settings.get('run.purpose'))
    check_recording(settings, what, simulated)
    check_all(settings, plan, simulated, plans_for(settings, what))


def pretend_run(settings, what, out, laps=5, plan=None, break_it=None, gusts=None):
    """One pretend flight. Returns (what the flight says, log, pretend rig, links)."""
    from rig.pretend import PretendRig
    pretend = PretendRig(settings)
    links = pretend_links(settings, pretend, roles_for(what))

    def start(flight):
        def step():
            if flight.flying:
                flight.step()
        pretend.world.every(1e6 / settings.get('flight.commands_per_s'), step)
        if break_it:
            break_it(pretend, links, flight)
    with RunLog(out, next_run_name(out, 'SIM-Phase0-' + what), settings) as log:
        ended = one_flight(settings, what, pretend.rig, pretend.world, links, log, PretendKeys(),
                           start, laps, plan, gusts, True)
    return ended, log, pretend, links


def one_flight(settings, what, rig, time, links, log, keys, start, laps, plan, gusts, simulated):
    if what == 'path':
        plans = drone_plans(settings, ALONE)
        return steady_laps(settings, rig, time, links, plans, log, keys, start, laps)
    leans = {}

    def start_watching(flight):
        if what in ('lean', 'brace'):
            watch_lean(flight, plan, leans)
        start(flight)
    ended = session(settings, rig, time, links, plan, log, gusts, keys, start_watching, None,
                    simulated, plans_for(settings, what))
    for words in lean_in_words(settings, ended[3], leans):
        say(words)
    return ended


def order(settings, speed, pattern, runs, seed):
    """Three runs of each path, shuffled. Print it, and write the seed in the notebook."""
    line = [path for path in PATHS for _ in range(runs)]
    random.Random(seed).shuffle(line)
    say('Random seed %d. Write it down.' % seed)
    for number, path in enumerate(line, 1):
        say('%2d. python -m flight.phase0 path --path %s --pattern %s --speed %s'
            % (number, path, pattern, speed))
    return line


def main(words=None):
    parser = argparse.ArgumentParser(description='Phase 0 flights in front of the fans, '
                                     'one drone. Pretend unless --real.')
    parser.add_argument('what', choices=['path', 'battery', 'lean', 'spread', 'brace',
                                         'scout', 'order'])
    parser.add_argument('--path', choices=PATHS)
    parser.add_argument('--pattern', help='fan pattern. Normally all_on')
    speed = parser.add_mutually_exclusive_group()
    speed.add_argument('--speed', choices=SPEEDS, help='a fan speed from step 2 of the page')
    speed.add_argument('--percent', type=int, help='fan speed, instead of run.fan_percent')
    parser.add_argument('--battery', help="the label on the battery")
    parser.add_argument('--laps', type=int, help='counted laps, normally 5')
    parser.add_argument('--gusts', type=int, help='good gusts to do (lean: of each type, '
                        'brace: at each warning lean)')
    parser.add_argument('--early', type=float, help='brace: how many ms before the gust arrives the '
                        'lean starts. Without it, warning_response.start_early_ms')
    parser.add_argument('--done', type=int, help='brace: good gusts already done, to go on where '
                        'the last flight stopped')
    parser.add_argument('--seed', type=int, help='order: the random seed')
    parser.add_argument('--out', help='folder for the logs')
    parser.add_argument('--real', action='store_true', help='REAL fans, flaps and drone')
    args = parser.parse_args(words)
    if args.what in ('path', 'lean', 'spread', 'brace', 'scout') and not args.path:
        parser.error('%s needs --path' % args.what)
    if args.gusts is not None and args.gusts < 1:
        parser.error('--gusts has to be at least 1')
    if args.what != 'brace' and (args.early is not None or args.done is not None):
        parser.error('--early and --done are only for brace')
    if args.early is not None and not 0 <= args.early <= 1000:
        parser.error('--early has to be from 0 to 1000 ms')
    try:
        if args.what == 'order':
            order(None, args.speed or 'low', args.pattern or 'all_on', 3,
                  random.SystemRandom().randrange(1, 1_000_000) if args.seed is None else args.seed)
            return 0
        settings, what = choose_settings(args), args.what
        if not args.real:
            say('SIMULATED. Nothing moves, and these numbers are not a result.')
        out = args.out or ('flight_logs' if args.real else 'sim_runs')
        if what == 'path':
            laps = settings.get('phase0_flight.laps') if args.laps is None else args.laps
            check_steady(settings, drone_plans(settings, ALONE), laps, not args.real)
            if args.real:
                return with_real_hardware(
                    settings, ALONE, out, 'Phase0-path',
                    lambda rig, time, links, keys, start, log: one_flight(
                        settings, what, rig, time, links, log, keys, start, laps, None, None,
                        False), report_laps)
            ended, log, _, _ = pretend_run(settings, what, out, laps)
            report_laps(*ended)
            say('Log written to ' + log.folder)
            return 0 if ended[2] else 1

        # The battery test goes on until the battery is low, so it only needs enough gusts.
        count = args.gusts or (999 if what == 'battery'
                               else settings.get('phase0_flight.%s_gusts' % what))
        plan = gust_plan(settings, what, count, 'flight' if args.real else 'pretend',
                         args.done or 0)
        check_gusts(settings, plan, what, not args.real)
        total = len(plan.gusts)

        def left():
            if what != 'battery' and plan.done < total:
                more = {'lean': '', 'brace': ' with --done %d and the same --gusts' % plan.done}
                say('%d of %d good gusts. Change the battery and do the rest%s.' % (
                    plan.done, total, more.get(what, ' with --gusts %d' % (total - plan.done))))
                if what == 'brace':
                    say('The next warning lean is %g degrees. If the drone landed early because it '
                        'drifted or leaned too far, do not go on. Look at the log first.'
                        % plan.next()['warning_lean_deg'])
        if args.real:
            code = with_real_hardware(
                settings, roles_for(what), out, 'Phase0-' + what,
                lambda rig, time, links, keys, start, log: one_flight(
                    settings, what, rig, time, links, log, keys, start, None, plan,
                    total - plan.done, False), report_gusts)
            left()
            return code
        while plan.done < total:        # a new flight each time the battery is used up
            ended, log, _, _ = pretend_run(settings, what, out, None, plan, None,
                                           total - plan.done)
            report_gusts(*ended)
            say('Log written to ' + log.folder)
            if what == 'brace' and ended[3].stopped_early:
                left()               # never raise the lean after a landing nobody looked at
                return 1
            if what == 'battery' or not ended[2].good:
                return 0 if ended[2].good else 1
        return 0
    except (SettingUnknown, SettingWrong) as why:
        say(str(why))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
