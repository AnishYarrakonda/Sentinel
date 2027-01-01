"""Practice with one drone and the two X's on the floor. Still air, fans off. Never data.

    python -m flight.two_marks hover --drone 2            up over X 1, 5 seconds, land on X 1
    python -m flight.two_marks trip --drone 2             up over X 1, across to X 2, land on X 2
    python -m flight.two_marks trip --drone 2 --pretend   try it with no hardware

Do the hover first. Each one waits for a person to type go. In the air:
    ENTER or Ctrl+C once   lands it gently, right where it is
    ENTER or Ctrl+C twice  cuts the motors, so it drops

All the flying and safety rules are in flight.py and safety.py, the same ones the paths
use. This file only says where the drone should be, and reports how it went.

It also watches each base station by itself. It won't take off on a weak signal, and it lands
if the position jumps.

The spots here are the drone's own Lighthouse numbers, in meters: X 1 is the zero spot and
+x points at X 2. They are NOT the coordinates in shared/coordinates.py, which start at the
fan wall. If a base station or an X moves, measure both marks again.
"""

import argparse
import math
import signal
from collections import deque

from flight.flight import Flight
from flight.fly_path import Keyboard, PretendKeys, fly, pretend_links, real_links, say
from flight.paths import Straight
from flight.safety import TrackingWatch
from shared.gust_log import RunLog, next_run_name
from shared.settings import SettingUnknown, SettingWrong, load

# What each drone read while it sat on X 1 and on X 2. The tape says they are 1 m apart.
MARKS = {
    'Drone 1': ((0.01, 0.00), (0.98, 0.00)),      # 30 Dec 2026
    'Drone 2': ((0.02, 0.01), (1.00, 0.01)),      # 31 Dec 2026
}
HEIGHT_M = 0.4                # low: tracking worked at waist height but never at chest height
HOVER_S = 5.0                 # how long the hover stays up
PAUSE_S = 2.0                 # the trip waits this long over each X, to settle
SPEED_M_S = 0.2
CUT_ABOVE_M = 1.2             # far over where it should ever be, so the motors stop
# The signal limits. All four are our guesses, not measured.
LEAST_HEARD = 0.5             # won't fly if a base station is heard less of the time than this
WARN_HEARD = 0.8              # says so below this
LONGEST_BOTH_GONE_S = 0.25    # the same for both at once. In the air it lands at 0.5 s
JUMP_M = 0.10                 # lands if the position moves this much from one reading to the next
MOTOR_STANDS_OUT = 10.0       # percent points above the other three. Our guess, not measured


class StationWatch(TrackingWatch):
    """Also keeps track of each base station by itself.

    Time is cut into pieces of 0.1 s. A station was heard in a piece if it gave a new angle
    in it. This looks at one of the deck's four sensors, so it can read a little low.
    """
    PIECE_US = 100_000

    def __init__(self, limit_us, keep_s):
        super().__init__(limit_us)
        self.keep = round(keep_s * 1e6 / self.PIECE_US)
        self.before = None
        self.pieces = deque()      # [number, station 1 heard, station 2 heard]
        self.gaps = deque()        # (when it ended, how long both were gone), in us
        self.last_us = None

    def look(self, device_us, angles):
        number = device_us // self.PIECE_US
        if not self.pieces or self.pieces[-1][0] != number:
            self.pieces.append([number, False, False])
        if self.before is not None:
            new = [a != b and math.isfinite(a) for a, b in zip(angles, self.before)]
            for station in (0, 1):
                self.pieces[-1][1 + station] |= new[station]
            if any(new):
                if self.last_us is not None:
                    self.gaps.append((device_us, device_us - self.last_us))
                self.last_us = device_us
        self.before = angles
        while self.pieces[0][0] < number - self.keep:
            self.pieces.popleft()
        while self.gaps and self.gaps[0][0] < device_us - self.keep * self.PIECE_US:
            self.gaps.popleft()
        return super().look(device_us, angles)

    def heard(self):
        """The share of the time each station was heard: (station 1, station 2)."""
        whole = list(self.pieces)[1:-1]          # the first and last one are not complete
        if not whole:
            return 0.0, 0.0
        return tuple(sum(piece[1 + n] for piece in whole) / len(whole) for n in (0, 1))

    def longest_gone_s(self):
        return max((gap for _, gap in self.gaps), default=math.inf) / 1e6


def weak_signal(watch):
    """The signal rule, used here and in drones/fly_both.py.

    Returns (what stops a takeoff, what a person should only know about).
    """
    problems, careful = [], []
    for number, share in enumerate(watch.heard(), 1):
        text = 'base station %d is heard only %.0f%% of the time' % (number, 100 * share)
        if share < LEAST_HEARD:
            problems.append(text + '. Clear its view or turn the drone')
        elif share < WARN_HEARD:
            careful.append(text)
    gone = watch.longest_gone_s()
    if gone > LONGEST_BOTH_GONE_S:
        problems.append('both base stations were gone at once ' + (
            'for %.2f s' % gone if math.isfinite(gone) else 'the whole time'))
    return problems, careful


class MarksFlight(Flight):
    """A flight that also refuses on a weak signal and lands if the position jumps."""

    def __init__(self, *args, **more):
        super().__init__(*args, **more)
        for drone in self.drones.values():
            drone.tracking = StationWatch(drone.tracking.limit_us,
                                          self.settings.get('flight.listen_s'))
        self.more_checks.append(self.signal_problems)
        self.on_reading = self.look_for_jump
        self._last = None

    def signal_problems(self):
        found = []
        for drone in self.drones.values():
            problems, careful = weak_signal(drone.tracking)
            found += ['%s: %s' % (drone.name, text) for text in problems]
            for text in careful:
                self.say('CAREFUL: ' + text)
        return found

    def take_off(self):
        for drone in self.drones.values():       # from here on, remember the whole flight
            drone.tracking.keep = round(self.settings.get('flight.max_flight_s') * 10)
            drone.tracking.pieces.clear()
        super().take_off()

    def look_for_jump(self, _, row):
        now = (row['sender_time_us'], row['x_m'], row['y_m'])
        before, self._last = self._last, now
        if before is None or not self.flying:
            return
        moved = math.dist(now[1:], before[1:])
        if moved > JUMP_M + (now[0] - before[0]) / 1e6:      # plus 1 m/s, if readings were lost
            self.land('its position jumped %.0f cm' % (100 * moved))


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


def choose_settings(pretend, drone):
    if pretend:
        from sim.run_gust import sim_settings
        settings = sim_settings()
    else:
        settings = load()
    ceiling = settings.get('room.ceiling_m')
    return settings.changed({
        'run.follower_drone': drone,
        'run.fan_percent': 0,
        'flight.start_spot_ok_m': 0.10,        # it has to really sit on X 1
        'flight.land_speed_m_s': 0.2,
        'flight.max_flight_s': 30,
        'flight.cut_if_above_ceiling_gap_m': ceiling - CUT_ABOVE_M})


def make_plan(settings, word):
    x1, x2 = MARKS[settings.get('run.follower_drone')]
    if word == 'hover':
        return MarksPlan(settings, x1, x1, HOVER_S)
    return MarksPlan(settings, x1, x2, PAUSE_S)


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


def signal_report(flight):
    return ['In the air it heard base station 1 %.0f%% and base station 2 %.0f%% of the time.'
            % tuple(100 * share for share in flight.drones['follower'].tracking.heard())]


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
    parser.add_argument('--drone', choices=['1', '2'], required=True, help='which drone flies')
    parser.add_argument('--pretend', action='store_true', help='use a pretend drone')
    parser.add_argument('--out', default='flight_logs', help='folder for the logs')
    args = parser.parse_args(words)

    links, name = {}, 'Drone ' + args.drone
    try:
        settings = choose_settings(args.pretend, name)
        plan = make_plan(settings, args.flight)
        plans = {'follower': plan}
        say('%s: %s only, %.1f m high, about %.0f seconds.' % (
            {'hover': 'HOVER over X 1', 'trip': 'TRIP from X 1 to X 2'}[args.flight], name,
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
            say('Connecting to %s...' % name)
            if not links['follower'].connect(settings.get('logging.drone_rate_hz')):
                say('%s is not answering. Is it on?' % name)
                return 1
        label = ('SIM-' if args.pretend else 'Practice-') + args.flight
        with RunLog(args.out, next_run_name(args.out, label), settings) as log:
            flight = fly(settings, plans, links, now_us, sleep, keys, log, MarksFlight)
            if flight:
                rows = list(flight.samples)
                flight.write()
                flight.write_clocks()
        if not flight:
            return 1
        say('Ended early: %s' % flight.stopped_early if flight.stopped_early else 'Flew it all.')
        for line in motor_report(rows, plan) + signal_report(flight):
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
