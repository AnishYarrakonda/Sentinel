"""Gusts with the wind sensor and no drones. Phase 0, step 7.

    python -m rig.gust_map --points grid                    the plan's 5 by 3 gust grid, G-med
    python -m rig.gust_map --points travel --gust G-fast    the travel-time table, one gust type
    python -m rig.gust_map --points travel --gust G-fast --from 3   go on at point 3
    python -m rig.gust_map --real --points grid --speed medium

Without --real nothing moves. A person moves the sensor from point to point, just like in
rig/wind_map.py, and the same three locks hold back real boards: the fan hold, the approved
Phase 0 page, and run.purpose. Each gust is done by the same code as in the main tests.
"""

import argparse

from shared.coordinates import x_from_flap_distance
from shared.settings import SettingUnknown, SettingWrong, load
from rig.boards import ARDUINO, StopNow
from rig.patterns import all_fans
from rig.plan import OneKind
from rig.session import GustRunner, NoDrones
from rig.wind_map import SPEEDS, WindMap, pretend_map, real_map, report

KINDS = ('grid', 'travel')
BAD_WIND_IN_A_ROW = 2      # stop at a point after this many gusts without a usable wind reading


def points(settings, kind):
    """(the places for the sensor, in order, how many gusts at each)."""
    get = settings.get
    if kind == 'grid':
        return [(get('gust_map.grid_from_flaps_m'), y, z) for z in get('gust_map.grid_heights_m')
                for y in get('gust_map.grid_y_m')], get('gust_map.grid_gusts')
    if kind != 'travel':
        raise SettingWrong('The points are one of: ' + ', '.join(KINDS))
    scout = (get('positions.scout_from_flaps_m'), get('positions.scout_y_m'),
             get('positions.scout_height_m'))
    return [scout] + [(far, get('positions.follower_y_m'), get('positions.follower_height_m'))
                      for far in get('gust_map.travel_from_flaps_m')], get('gust_map.travel_gusts')


class GustMap(WindMap):
    """The steps of a wind map, with gusts at each point instead of 30 seconds of wind."""

    def __init__(self, *args, gusts=1, **more):
        super().__init__(*args, **more)
        plan = OneKind([self.settings.get('run.gust_type')], gusts,
                       self.settings.get('run.random_seed'), NoDrones.used_for)
        self.gusts = gusts
        self.runner = GustRunner(self.settings, self.rig, self.time, NoDrones(), self.log, plan,
                                 args[5], say=self.say)
        self.runner.clock = self.runner.wind.clock = self.clock

    def record(self, number, place):
        runner, get = self.runner, self.settings.get
        from_flaps, y, z = place
        runner.wind.spot = (x_from_flap_distance(self.settings, from_flaps), y, z)
        # Every point gets its own random waits.
        runner.plan = OneKind([get('run.gust_type')], self.gusts, '%s-%d' % (
            get('run.random_seed'), number), NoDrones.used_for)
        self.rig.on_wind = runner.wind.heard
        self.say('%d gusts: sensor %.2f m from the flaps, y %+.2f m, %.2f m high.' % (self.gusts, *place))
        failed = bad_wind = 0
        while (gust := runner.plan.next()) is not None:
            failed = failed + 1 if runner.one_gust(gust) else 0
            if failed >= get('gust_schedule.failed_gusts_in_a_row'):
                raise StopNow('%d gusts in a row had no flap switch time' % failed)
            bad_wind = bad_wind + 1 if runner.wind_problem else 0
            if bad_wind >= BAD_WIND_IN_A_ROW:
                break
        self.rig.set_fans({fan: 0 for fan in all_fans(self.settings)})
        self.rig.tell(ARDUINO, 'c')
        return runner.wind_problem if bad_wind >= BAD_WIND_IN_A_ROW else None


def main(words=None):
    parser = argparse.ArgumentParser(description='Gusts with the wind sensor and no drones. '
                                     'Pretend unless --real.')
    parser.add_argument('--points', choices=KINDS, default='travel',
                        help='grid: the 5 by 3 gust grid. travel: the travel-time table')
    parser.add_argument('--gust', help='gust type. The grid uses G-med')
    speed = parser.add_mutually_exclusive_group()
    speed.add_argument('--speed', choices=SPEEDS, help='a fan speed from step 2 of the page')
    speed.add_argument('--percent', type=int, help='fan speed, instead of run.fan_percent')
    parser.add_argument('--gusts', type=int, help='gusts at each point, instead of the plan\'s '
                        'number')
    parser.add_argument('--from', type=int, default=1, dest='first', help='start at this point')
    parser.add_argument('--out', help='folder for the logs')
    parser.add_argument('--real', action='store_true', help='REAL fans and flaps')
    args = parser.parse_args(words)
    if args.points == 'travel' and not args.gust:
        parser.error('--points travel needs --gust, such as --gust G-fast. Do one run for each')
    try:
        if args.real:
            settings = load()
        else:
            from rig.pretend import sim_settings
            settings = sim_settings({'wind_sensor.kind': 'rev_p'})
        if args.speed:
            args.percent = settings.get('wind_map.low_medium_high_percent')[
                SPEEDS.index(args.speed)]
        changes = {'run.gust_type': args.gust or 'G-med', 'run.fan_percent': args.percent,
                   'run.fan_pattern': 'all_on'}
        settings = settings.changed({k: v for k, v in changes.items() if v is not None})
        if settings.get('run.gust_type') not in settings.names('gusts'):
            parser.error('--gust is one of: ' + ', '.join(settings.names('gusts')))
        places, gusts = points(settings, args.points)
        gusts = gusts if args.gusts is None else args.gusts
        if gusts < 1:
            parser.error('--gusts has to be at least 1')
        if not 1 <= args.first <= len(places):
            parser.error('--from has to be 1 to %d' % len(places))

        def make(*parts):
            return GustMap(*parts, gusts=gusts)
        if args.real:
            real_map(settings, places, args.out or 'rig_runs', args.first, make, 'Phase0-travel')
            return
        reason, missing, next_point, _, folder = pretend_map(
            settings, places, args.out or 'sim_runs', args.first, make=make,
            label='Phase0-travel')
        print('SIMULATED RUN. Nothing moved, and its numbers are not a result.')
        report(reason, missing, next_point)
        print('Log written to ' + folder)
    except (SettingUnknown, SettingWrong) as why:
        raise SystemExit(str(why))


if __name__ == '__main__':
    main()
