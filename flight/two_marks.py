"""Practice with one drone and the two X's on the floor. Still air, fans off. Never data.

    python -m flight.two_marks hover            up over X 1, stay 5 seconds, land on X 1
    python -m flight.two_marks trip             up over X 1, across to X 2, land on X 2
    python -m flight.two_marks trip --pretend   try it with no hardware

Do the hover first. Each one waits for a person to type go. In the air:
    ENTER or Ctrl+C once   lands it gently, right where it is
    ENTER or Ctrl+C twice  cuts the motors, so it drops

All the flying and safety rules are in flight.py and safety.py, the same ones the paths
use. This file only says where the drone should be, and reports how it went.

The spots here are the drone's own Lighthouse numbers, in meters: X 1 is the zero spot and
+x points at X 2. They are NOT the coordinates in shared/coordinates.py, which start at the
fan wall. If a base station or an X moves, measure both marks again.
"""

import argparse
import math
import signal

from flight.fly_path import Keyboard, PretendKeys, fly, pretend_links, real_links, say
from flight.paths import Straight
from shared.gust_log import RunLog, next_run_name
from shared.settings import SettingUnknown, SettingWrong, load

DRONE = 'Drone 1'
# What Drone 1 read while it sat on each X, 30 Dec 2026. The tape says they are 1 m apart.
X1 = (0.01, 0.00)
X2 = (0.98, 0.00)
HEIGHT_M = 0.4                # low: tracking worked at waist height but never at chest height
HOVER_S = 5.0                 # how long the hover stays up
PAUSE_S = 2.0                 # the trip waits this long over each X, to settle
SPEED_M_S = 0.2
CUT_ABOVE_M = 1.2             # far over where it should ever be, so the motors stop
MOTOR_STANDS_OUT = 10.0       # percent points above the other three. Our guess, not measured


class MarksPlan:
    """Up over one X, across to the other, and stop there. flight.py does the landing."""

    def __init__(self, settings, start, end, wait_s):
        speed_up = settings.get('paths.speed_up_m_s2')
        self.floor_spot = (*start, 0.0)
        over_start = (*start, HEIGHT_M)
        self.above = (*end, HEIGHT_M)          # flight.py lands straight down from here
        self.climb = Straight(self.floor_spot, over_start,
                              settings.get('flight.climb_speed_m_s'), speed_up)
        self.across = Straight(over_start, self.above, SPEED_M_S, speed_up)
        self.path_start_s = self.climb.seconds + wait_s
        self.path_end_s = self.path_start_s + self.across.seconds
        self.end_s = self.path_end_s + (wait_s if self.across.length else 0.0)

    def on_path(self, seconds):
        return self.path_start_s <= seconds < self.path_end_s

    def spot(self, seconds):
        """Where the drone should be this many seconds after takeoff."""
        if seconds < self.climb.seconds:
            return self.climb.spot(seconds)
        return self.across.spot(seconds - self.path_start_s)

    def speed(self, seconds, step=0.01):
        a, b = self.spot(seconds - step), self.spot(seconds + step)
        return tuple((q - p) / (2 * step) for p, q in zip(a, b))


def choose_settings(pretend):
    if pretend:
        from sim.run_gust import sim_settings
        settings = sim_settings()
    else:
        settings = load()
    ceiling = settings.get('room.ceiling_m')
    return settings.changed({
        'run.follower_drone': DRONE,
        'run.fan_percent': 0,
        'flight.start_spot_ok_m': 0.10,        # it has to really sit on X 1
        'flight.land_speed_m_s': 0.2,
        'flight.max_flight_s': 30,
        'flight.cut_if_above_ceiling_gap_m': ceiling - CUT_ABOVE_M})


def make_plan(settings, word):
    if word == 'hover':
        return MarksPlan(settings, X1, X1, HOVER_S)
    return MarksPlan(settings, X1, X2, PAUSE_S)


def motor_report(rows, plan):
    """How hard each motor worked while it hovered. Returns the lines to print."""
    up = [row for row in rows if row['command_z_m'] is not None
          and abs(row['command_z_m'] - HEIGHT_M) < 0.01 and row['z_m'] > HEIGHT_M / 2]
    if not up or not any(row['motor1'] for row in up):
        return ['No motor readings.']
    push = [100 * sum(row['motor%d' % n] for row in up) / len(up) / 65535 for n in (1, 2, 3, 4)]
    lines = ['Motors while it was up: ' + ', '.join(
        'M%d %.0f%%' % (n, p) for n, p in enumerate(push, 1))]
    for n, p in enumerate(push, 1):
        others = (sum(push) - p) / 3
        if p - others > MOTOR_STANDS_OUT:
            lines.append('MOTOR %d WORKS HARDER than the others (%.0f%%, they average %.0f%%). '
                         "Don't fly again until we've looked at it." % (n, p, others))
    return lines


def landing_report(rows, plan):
    """How far from the X it ended up, by its own reading."""
    if not rows:
        return ['No readings.']
    last = rows[-1]
    off = math.dist((last['x_m'], last['y_m']), plan.above[:2])
    if not math.isfinite(off) or not last['z_m'] < 0.10:
        return ['Its last reading does not say where it landed. Look before you walk up to it.']
    return ['By its own reading it sits %.0f cm from the X. Check that with a tape.' % (100 * off)]


def main(words=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('flight', choices=['hover', 'trip'])
    parser.add_argument('--pretend', action='store_true', help='use a pretend drone')
    parser.add_argument('--out', default='flight_logs', help='folder for the logs')
    args = parser.parse_args(words)

    links = {}
    try:
        settings = choose_settings(args.pretend)
        plan = make_plan(settings, args.flight)
        plans = {'follower': plan}
        say('%s: %s only, %.1f m high, about %.0f seconds.' % (
            {'hover': 'HOVER over X 1', 'trip': 'TRIP from X 1 to X 2'}[args.flight], DRONE,
            HEIGHT_M, plan.end_s + HEIGHT_M / settings.get('flight.land_speed_m_s')))
        if args.pretend:
            say('PRETEND DRONE. This only tests code. It is not a result.')
            links, now_us, sleep = pretend_links(settings, plans)
            keys = PretendKeys()
        else:
            say('PRACTICE. This flight does not count as data.')
            links, now_us, sleep = real_links(settings, plans)
            keys = Keyboard()
            if hasattr(signal, 'SIGHUP'):      # a closed window should land, not drop
                signal.signal(signal.SIGHUP, signal.SIG_IGN)
            say('Connecting to %s...' % DRONE)
            if not links['follower'].connect(settings.get('logging.drone_rate_hz')):
                say('%s is not answering. Is it on?' % DRONE)
                return 1
        label = ('SIM-' if args.pretend else 'Practice-') + args.flight
        with RunLog(args.out, next_run_name(args.out, label), settings) as log:
            flight = fly(settings, plans, links, now_us, sleep, keys, log)
            if flight:
                rows = list(flight.samples)
                flight.write()
                flight.write_clocks()
        if not flight:
            return 1
        say('Ended early: %s' % flight.stopped_early if flight.stopped_early else 'Flew it all.')
        for line in motor_report(rows, plan):
            say(line)
        if not flight.stopped_early:
            for line in landing_report(rows, plan):
                say(line)
        say('Saved in %s' % log.folder)
        if not args.pretend:
            say('The motors are locked. Turn the drone off and on before the next flight.')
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
