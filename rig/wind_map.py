"""Records the wind with the flaps held open: no gusts, no drones. Phase 0, steps 2 and 5.

    python -m rig.wind_map                          a pretend run. Nothing moves
    python -m rig.wind_map --points grid --pattern half_on
    python -m rig.wind_map --points grid --from 12  go on at point 12
    python -m rig.wind_map --real --points check --speed low

A person moves the sensor from point to point. The fan power is OFF whenever
someone is near the wall, and the program asks for that every time. The steps
are from the draft Phase 0 page. --real refuses until a person has lifted the
fan hold, and marked the Phase 0 page as approved.
"""

import argparse

from shared.clocks import ClockMatch
from shared.coordinates import x_from_flap_distance
from shared.gust_log import RunLog, next_run_name
from shared.settings import SettingUnknown, SettingWrong, load
from rig.boards import ARDUINO, Rig, StopNow
from rig.patterns import all_fans, fan_speeds
from rig.wind_sensor import WindLog, flat_since, make_sensor

KINDS = ('check', 'grid', 'low', 'heights')
SPEEDS = ('low', 'medium', 'high')
TRIES = 2       # stop if the sensor gives nothing this many times at one point


def points(settings, kind):
    """The places for the sensor, in order: (meters from the flaps, y, height)."""
    get = settings.get
    follower_at = get('positions.follower_from_flaps_main_m')
    if kind == 'check':
        return [(get('positions.scout_from_flaps_m'), get('positions.scout_y_m'),
                 get('positions.scout_height_m')),
                (follower_at, get('positions.follower_y_m'), get('positions.follower_height_m'))]
    if kind == 'heights':
        return [(follower_at, get('positions.follower_y_m'), z) for z in get('wind_map.heights_m')]
    if kind not in KINDS:
        raise SettingWrong('The points are one of: ' + ', '.join(KINDS))
    step = get('wind_map.%s_step_m' % kind)
    start, end, side = (get('wind_map.' + name) for name in ('from_flaps_start_m',
                                                             'from_flaps_end_m', 'to_each_side_m'))
    return [(round(start + i * step, 3), round(-side + j * step, 3),
             get('wind_map.%s_height_m' % kind))
            for i in range(round((end - start) / step) + 1)
            for j in range(round(2 * side / step) + 1)]


def check_before_start(settings, simulated):
    """Stop before anything turns on if this isn't allowed or a number is missing."""
    if not simulated:
        if not settings.get('fans.full_wall_allowed'):
            raise SettingWrong('SAFETY HOLD: the full fan wall may not run until the fan power '
                               'question is settled. Only a person may lift it, in settings.toml '
                               '(fans.full_wall_allowed).')
        if settings.get('flight.phase_0_page_approved') is not True:
            raise SettingWrong('The Phase 0 page is not approved, so no calibration run may '
                               'start (flight.phase_0_page_approved). Only a person changes that.')
        if settings.get('run.purpose') != 'calibration':
            raise SettingWrong('This is a calibration run, but run.purpose is %r.'
                               % settings.get('run.purpose'))
    if make_sensor(settings) is None:
        raise SettingWrong('There is no wind sensor in the settings (wind_sensor.kind).')
    settings.get('fans.settle_s')
    settings.get('wind_map.air_settle_s')
    speeds = set(speeds_for(settings).values())
    if len(speeds) > 1 and settings.get('fans.speed_from') == 'hubs':
        raise SettingWrong('This pattern needs some fans off, and the hubs give every fan the '
                           'same speed. It needs the Picos.')


def speeds_for(settings):
    percent = settings.get('run.fan_percent')
    if not 0 < percent <= 100:
        raise SettingWrong('The fan speed has to be above 0 and at most 100 percent.')
    return fan_speeds(settings, settings.get('run.fan_pattern'), percent, [])


class WindMap:
    def __init__(self, settings, rig, time, log, ask, simulated, say=print):
        """ask(question, place) shows a person the question and returns what they typed."""
        check_before_start(settings, simulated)
        self.settings, self.rig, self.time, self.log = settings, rig, time, log
        self.ask, self.say = ask, say
        self.clock = ClockMatch(settings.get('arduino.clock_wraps_at_us'))
        self.wind = WindLog(settings, self.clock, log)
        self.speeds = speeds_for(settings)
        self.readings = []

    def run(self, places, first=1):
        """Record every place from number first on. Returns (reason, unconfirmed boards,
        the next point to do, or None if all are done). Always ends with a stop."""
        number, reason = first, 'finished'
        place = None
        self.recording = False
        try:
            self.rig.start_watching()
            for _ in range(2):          # two checks show how fast the Arduino's clock runs
                self.check_clock()
                self.time.run_for(1_100_000)
            self.rig.on_wind = self.heard
            self.rig.tell(ARDUINO, 'w 1')
            for number in range(first, len(places) + 1):
                place = places[number - 1]
                self.one_place(number, len(places), place)
            number = None
        except StopNow as why:
            reason = str(why)
        except KeyboardInterrupt:
            reason = 'someone pressed Ctrl-C'
        finally:
            missing = self.rig.stop_everything()
            if self.recording:          # keep what there is, but it can't count
                self.save(number, place, 'stopped early')
        return reason, missing, number

    def one_place(self, number, count, place):
        name = 'Point %d of %d' % (number, count)
        for _ in range(TRIES):
            self.person('off', '%s. Turn the FAN POWER OFF, wait until every blade stands still, '
                               'then type off: ' % name)
            self.person('go', '%s. Put the sensor %.2f m from the flaps, y = %+.2f m (plus is the '
                              'cooler side), %.2f m high. Then everyone out, safety glasses on, '
                              'FAN POWER ON. Everyone clear? Type go: ' % ((name,) + place), place)
            problem = self.record(number, place)
            if problem is None:
                return
            self.say('%s gave no wind (%s). Do it again. Check the sensor and its wires, with the '
                     'fan power OFF.' % (name, problem))
        raise StopNow('the wind sensor gave nothing %d times at point %d' % (TRIES, number))

    def person(self, word, question, place=None):
        """Only the exact word goes on. Anything else, such as ENTER, stops everything."""
        if self.ask(question, place).strip().lower() != word:
            raise StopNow('nobody typed %s' % word)

    def record(self, number, place):
        get = self.settings.get
        self.rig.tell(ARDUINO, 'o')     # flaps first, so the wind builds up slowly
        self.rig.set_fans(self.speeds)
        limit = self.time.now_us + get('fans.steady_timeout_s') * 1e6
        while not self.rig.fans_steady():
            if self.time.now_us > limit:
                raise StopNow('the fans did not get steady')
            self.time.run_for(50_000)
        self.time.run_for(get('wind_map.air_settle_s') * 1e6)
        self.say('Recording %.2f m from the flaps, y %+.2f m, %.2f m high, for %d seconds. SAFETY '
                 'GLASSES ON, THEN PHOTO: THE THREADS AT THE SENSOR, from outside the lane.'
                 % (*place, get('wind_map.record_s')))
        self.readings, self.recording = [], True
        self.time.run_for(get('wind_map.record_s') * 1e6)
        self.recording = False
        self.rig.set_fans({fan: 0 for fan in all_fans(self.settings)})
        self.rig.tell(ARDUINO, 'c')
        self.check_clock()
        return self.save(number, place)

    def heard(self, *reading):
        if self.recording:
            self.readings.append(reading)

    def save(self, number, place, spoiled=None):
        """Write this point down. Returns what is wrong with it, or None."""
        self.recording = False
        from_flaps, y, z = place
        problems = [problem or spoiled for problem in self.wind.problems(self.readings)]
        # With the fans on, real air never gives one number the whole time. A calm moment is fine.
        since = flat_since(self.settings, self.readings, problems)
        if since is not None and not any(problem is None for problem in problems[:since]):
            problems = [problem or 'stuck' for problem in problems]
        self.wind.write(None, (x_from_flap_distance(self.settings, from_flaps), y, z),
                        self.readings, problems)
        bad = [problem for problem in problems if problem]
        wanted = self.settings.get('wind_map.record_s') * self.settings.get(
            'wind_sensor.readings_per_s')
        problem = spoiled
        if problem is None and len(problems) < wanted * 0.9:
            problem = 'only %d of %d readings' % (len(problems), wanted)
        elif problem is None and len(bad) > len(problems) / 2:
            problem = max(set(bad), key=bad.count)
        now = self.time.now_us
        self.log.write('events', {
            'gust_number': None, 'event': 'wind_point', 'sender': 'computer', 'receiver': None,
            'sender_time_us': now, 'sender_time_shared_us': now, 'arrival_time_shared_us': None,
            'detail': 'point %d, %.2f m from the flaps, y %.2f m, %.2f m high: %s' % (
                number, from_flaps, y, z, problem or 'good')})
        self.log.flush()
        return problem

    def check_clock(self):
        self.log.write('clocks', self.rig.ask_time(self.clock))


def report(reason, missing, next_point):
    print('Run over: %s.' % reason)
    if next_point:
        print('To go on later, use the same command with --from %d.' % next_point)
    if missing:
        print('DANGER: the %s did not confirm the stop. TURN THE FAN POWER SWITCH OFF NOW.'
              % ' and the '.join(missing))
    else:
        print('Every board confirmed: fans at 0 percent, flaps closed.')


def pretend_map(settings, places, out, first=1, say=print, ask=None, make=WindMap,
                label='Phase0-map', break_it=None):
    from rig.pretend import PretendRig
    pretend = PretendRig(settings)
    if break_it:
        break_it(pretend)

    def person(question, place):
        """Does what the screen says."""
        if place:
            pretend.boards[ARDUINO].sensor_at = place
        return 'go' if 'Type go' in question else 'off'

    with RunLog(out, next_run_name(out, 'SIM-' + label), settings) as log:
        wind_map = make(settings, pretend.rig, pretend.world, log, ask or person, True, say)
        return (*wind_map.run(places, first), pretend, log.folder)


def real_map(settings, places, out, first, make=WindMap, label='Phase0-map'):
    check_before_start(settings, simulated=False)
    from rig.real_ports import RealTime, connect
    from rig.run import names_needed, person_says
    print('Opening the USB ports restarts the Arduino, and the fans can jump to full speed.')
    if not person_says('off', 'Is the FAN POWER OFF? Type off: '):
        raise SystemExit('Stopped. Turn the fan power off first.')
    time = RealTime()
    rig = Rig(settings, time)

    def person(question, place):
        """Waits for a line without going silent, so a board that drops out is noticed."""
        typed = []
        time.on_typed = typed.append
        print(question, end='', flush=True)
        while not typed:
            time.run_for(50_000)
        time.on_typed = rig.person_stops
        return typed[0]

    reason, missing, next_point = 'stopped before the start', [], first
    try:
        try:
            connect(settings, rig, time, names_needed(settings))
            print('Our Designated Supervisor is here. One person stands at the fan power switch '
                  'the whole time.\nPress ENTER at any time to stop everything.')
            time.on_typed = rig.person_stops
            with RunLog(out, next_run_name(out, label), settings) as log:
                wind_map = make(settings, rig, time, log, person, False)
                reason, missing, next_point = wind_map.run(places, first)
        except StopNow as why:
            reason, missing = str(why), rig.stop_everything()
        report(reason, missing, next_point)
        print('Turn the FAN POWER OFF now, before anyone steps in or unplugs a USB cable.')
    finally:
        for port in time.ports:
            port.close()


def main(words=None):
    parser = argparse.ArgumentParser(description='Record a wind map. Pretend unless --real.')
    parser.add_argument('--points', choices=KINDS, default='check',
                        help='check: scout and follower spot. grid: the map. low: the coarse map '
                             'at scout height. heights: up and down at the follower spot')
    parser.add_argument('--pattern', help='fan pattern, instead of run.fan_pattern')
    speed = parser.add_mutually_exclusive_group()
    speed.add_argument('--speed', choices=SPEEDS, help='a fan speed from step 2 of the page. '
                       'They are starting guesses until the wind is measured')
    speed.add_argument('--percent', type=int, help='fan speed, instead of run.fan_percent')
    parser.add_argument('--from', type=int, default=1, dest='first', help='start at this point')
    parser.add_argument('--out', help='folder for the logs')
    parser.add_argument('--real', action='store_true', help='REAL fans and flaps')
    args = parser.parse_args(words)
    try:
        if args.real:
            settings = load()
        else:
            from rig.pretend import sim_settings
            settings = sim_settings({'wind_sensor.kind': 'rev_p'})
        if args.speed:
            args.percent = settings.get('wind_map.low_medium_high_percent')[
                SPEEDS.index(args.speed)]
        changes = {'run.fan_pattern': args.pattern, 'run.fan_percent': args.percent}
        settings = settings.changed({k: v for k, v in changes.items() if v is not None})
        places = points(settings, args.points)
        if not 1 <= args.first <= len(places):
            parser.error('--from has to be 1 to %d' % len(places))
        if args.real:
            real_map(settings, places, args.out or 'rig_runs', args.first)
            return
        reason, missing, next_point, _, folder = pretend_map(
            settings, places, args.out or 'sim_runs', args.first)
        print('SIMULATED RUN. Nothing moved, and its numbers are not a result.')
        report(reason, missing, next_point)
        print('Log written to ' + folder)
    except (SettingUnknown, SettingWrong) as why:
        raise SystemExit(str(why))


if __name__ == '__main__':
    main()
