"""IDEA, not in the approved plan: should the follower dodge a gust instead of bracing for it?

    python -m sim.dodge

The scout hovers in front of the fans. The follower flies back and forth on a straight line
across the wind, 0.75 or 1.50 m further downwind. When the scout feels a gust it warns, and the
follower does one of three things:

    nothing   no warning was sent
    brace     leans into the wind just before the gust arrives (our real warning code)
    dodge     stops on its line, climbs out of the wind, waits there, then comes back and goes on

Every number about wind and motion here is a GUESS, so this can't say what real drones will do.
It is for thinking about the idea before anyone builds it. Never use its output as a result.
"""

import argparse
import csv
import itertools
import math
import os
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from statistics import fmean
from types import SimpleNamespace

from control.pretend_gust import FollowerInSim
from shared.coordinates import flap_distance_from_x, follower_spot, scout_spot
from shared.warning import DelayQueue, arrival_time_ms
from sim.pretend_drones import PretendFollower, PretendScout, pid_stand_in
from sim.run_gust import sim_settings
from sim.wind import FanWall
from sim.world import Link, World

RESPONSES = ('nothing', 'brace', 'dodge')
STEP_S = 0.01
GUST_AT_S = 2.5          # the flaps start to open. The drones settle before that
WATCH_S = 6.0            # measured from time zero, the flap switch. Long enough for every dodge to end
MOST_ACCELERATION = 3.5  # GUESS, m/s2 up or down. Near the limit of what it can lift on a low battery
LIFT_LAG_S = 0.06        # GUESS. How long the motors take, the same as sim.lean_lag_ms
CLIMB_M_S = 1.0          # maker: the most the drone's own height control asks for (zVelMax)
HEIGHT_KP = 2.0          # maker: wanted climb speed for each meter of height error (zKp)
SPEED_KP = 7.0           # GUESS, worked out from the maker's settings: m/s2 for each m/s too slow
CLEAR_SHARE = 0.10       # "out of the wind" means 10 percent of the full wind or less
WAIT_S = 1.2             # waits this long after the gust should arrive. The longest gust is 0.8 s
LONGEST_WAIT_S = 4.0     # if the arrival time can't be trusted
WIND_READINGS = 5        # the scout averages this many wind readings, like estimator.average_readings
# The brace is tuned on G-med at 2.5 m/s (--tune), then used everywhere.
BRACE = {'warning_response.lean_deg_per_m_s': 1.0, 'warning_response.start_early_ms': 300}


def case(response='dodge', wind=2.5, gust='G-slow', spacing='main', delay=0, seed=1, **other):
    """One gust to try. other: window_s, gentle, climb_m_s, false_alarm, and settings with __ for the dot."""
    return dict(response=response, wind=wind, gust=gust, spacing=spacing, delay=delay, seed=seed) | other


def clear_height(wall, from_flaps_m, start_z):
    """The lowest height above start_z where the steady wind is down to CLEAR_SHARE."""
    z = start_z
    while wall._share_of_full(from_flaps_m, 0.0, z) > CLEAR_SHARE:
        z += 0.01
    return z


def gust_arrives(wall, from_flaps_m, z, zero_s):
    """When half of the gust's rise has reached the line, in s after time zero. Worked out after
    the flight, without the roughness, so one swirl can't move it. The follower is never told."""
    calm = SimpleNamespace(settings=wall.world.settings.changed(
        {'sim.swirl_middle_share': 0.0, 'sim.swirl_edge_share': 0.0}), now_us=0)
    smooth = FanWall(calm)
    smooth.percent, smooth.flap_changes = wall.percent, wall.flap_changes
    winds = []
    for step in range(round(WATCH_S / STEP_S)):
        calm.now_us = (zero_s + step * STEP_S) * 1e6
        winds.append(smooth.wind_at(from_flaps_m, z))
    return next(step for step, wind in enumerate(winds) if wind >= max(winds) / 2) * STEP_S


class WindowedWind:
    """The scout's wind estimate: the true wind plus noise, averaged over the last readings."""

    def __init__(self, readings):
        self.last = deque([0.0] * readings, maxlen=readings)

    def __call__(self, drone):
        get = drone.world.settings.get
        self.last.append(drone.wind + drone.world.random.gauss(0, get('sim.wind_estimate_noise_m_s')))
        return max(0.0, fmean(self.last))


class CrossingFollower(PretendFollower):
    """Flies back and forth across the wind, and braces, dodges or does nothing."""

    def __init__(self, *args, response, clear_z, climb_m_s, gentle, phase_s, **more):
        self.response, self.clear_z, self.gentle = response, clear_z, gentle
        self.climb_m_s = climb_m_s
        self.along_s = phase_s         # how far along the line it is, in seconds of flying
        self.target_z = None           # the height it dodges to, while it is dodging
        self.back_ms = None
        self.lift = 0.0
        self.paused_s = 0.0
        self.got_clear_s = None
        super().__init__(*args, **more)

    def _spot(self, now_us):
        """Its place on the line from A to B. It stops there while it dodges."""
        get = self.world.settings.get
        length, speed = get('paths.line_length_m'), get('paths.speed_m_s')
        ahead = 0 if self.target_z is not None else (now_us - self.world.now_us) / 1e6
        gone = speed * (self.along_s + ahead) % (2 * length)
        x, y, z = self.center
        return x, y - length / 2 + min(gone, 2 * length - gone), z

    def think(self):
        before = self.warning
        super().think()
        now = self.world.now_us / 1000
        if self.response == 'dodge' and self.warning is not before and not self.warning.is_update:
            arrival = arrival_time_ms(self.world.settings, self.warning, self.seen[0])
            if self.target_z is None:
                self.target_z = self.clear_z
            latest = now + LONGEST_WAIT_S * 1000
            self.back_ms = latest if arrival is None else min(latest, max(now, arrival) + WAIT_S * 1000)
        if self.target_z is not None:
            if self.got_clear_s is None and self.position[2] >= self.clear_z - 0.02:
                self.got_clear_s = now / 1000
            if now >= self.back_ms:
                self.target_z = self.center[2]
                if abs(self.position[2] - self.center[2]) < 0.05:
                    self.target_z = None
        if self.target_z is None:
            self.along_s += STEP_S
        else:
            self.paused_s += STEP_S

    def height_push(self):
        """Lift minus weight, in m/s2. Gentle: the drone is just sent to the new height, and its
        own control slows down all the way there. Otherwise it climbs at full speed and brakes late."""
        off = (self.center[2] if self.target_z is None else self.target_z) - self.seen[2]
        speed = HEIGHT_KP * abs(off)
        if self.target_z is not None and not self.gentle:
            speed = max(speed, math.sqrt(MOST_ACCELERATION * abs(off)))
        wanted = math.copysign(min(self.climb_m_s, speed), off)
        push = SPEED_KP * (wanted - self.speed[2])
        push = max(-MOST_ACCELERATION, min(MOST_ACCELERATION, push))
        self.lift += (push - self.lift) * (1 - math.exp(-STEP_S / LIFT_LAG_S))
        return self.lift


def fly(response, wind, gust, spacing, delay, seed, window_s=None, gentle=False,
        climb_m_s=CLIMB_M_S, false_alarm=False, **other):
    """Fly one gust. Returns what happened to the follower."""
    front = other.pop('front_share', 1.0) * wind
    # T1 and T2 fly the drone's standard PID, without and with the brace
    settings = sim_settings(BRACE | {
        'run.test': 'T2' if response == 'brace' else 'T1', 'run.gust_type': gust,
        'run.spacing': spacing, 'run.random_seed': seed, 'sim.lean_strength': 0.0,
        'sim.wind_at_flaps_m_s': wind, 'sim.front_speed_m_s': front}
        | {name.replace('__', '.'): value for name, value in other.items()})
    get = settings.get
    world = World(settings, seed)
    wall = FanWall(world)
    off = get('gusts.%s.rows_off' % gust)
    for row, column in wall.percent:
        wall.percent[row, column] = 0 if row in off else get('run.fan_percent')
    center = follower_spot(settings)
    from_flaps = flap_distance_from_x(settings, center[0])
    flying = FollowerInSim(settings, None, lambda *event: None)

    def controller(drone, spot, spot_speed):
        return flying(drone, spot, spot_speed)[:2] + [drone.height_push()]

    released = []
    follower = CrossingFollower(
        world, wall, 'follower', center, True, controller, queue=DelayQueue(delay),
        on_release=lambda warning, arrival: released.append((world.now_us / 1e6, warning, arrival)),
        response=response, clear_z=clear_height(wall, from_flaps, center[2]), climb_m_s=climb_m_s,
        gentle=gentle, phase_s=world.random.uniform(0, 2 * get('paths.line_length_m')
                                                    / get('paths.speed_m_s')))
    # A warning goes scout, computer, follower, like on the real computer route
    last = Link(world, 'radio', follower.receive_warning).send
    readings = WIND_READINGS if window_s is None else round(window_s / STEP_S)
    scout = PretendScout(
        world, wall, 'scout', scout_spot(settings), False, pid_stand_in,
        estimator=WindowedWind(readings),
        send_warning=None if response == 'nothing' else Link(world, 'radio', last).send)
    for drone in (scout, follower):      # clock errors are tested in sim.run_gust, not here
        now = drone.clock.now_us()
        drone.match.add([(0, now, 0)])

    opening_s = get('sim.flap_opening_ms') / 1000
    zero = GUST_AT_S + opening_s         # time zero: the flap switch closes
    world.after(GUST_AT_S * 1e6, lambda: wall.move_flaps(1))
    # Like rig program 1.3, the flaps start to close open_ms after they started to open
    world.after(GUST_AT_S * 1e6 + get('gusts.%s.open_ms' % gust) * 1000, lambda: wall.move_flaps(0))
    if false_alarm:                      # the flaps stay shut, but the scout warns anyway
        wall.move_flaps = lambda target: None
        def warn():
            scout.hit, scout.peak = (scout.shared_ms(), tuple(scout.seen)), wind
            scout._send(scout.shared_ms(), None)
            scout.hit = None
        if response != 'nothing':
            world.after(zero * 1e6, warn)

    rows = []
    def note():
        x, _, z = follower.position
        rows.append((world.now_us / 1e6 - zero, math.hypot(x - center[0], z - center[2]),
                     abs(x - center[0]), follower.wind))
    world.every(STEP_S * 1e6, note)
    world.run_for((zero + WATCH_S) * 1e6)

    after = [row for row in rows if row[0] > 0]
    arrives = None if false_alarm else gust_arrives(wall, from_flaps, center[2], zero)
    got = released[0][0] - zero if released else None
    clear = None if follower.got_clear_s is None else follower.got_clear_s - zero
    return {
        'average_cm': 100 * fmean(row[1] for row in after),     # off the line: height and downwind
        'peak_cm': 100 * max(row[1] for row in after),
        'downwind_peak_cm': 100 * max(row[2] for row in after),
        'wind_felt_m_s': max(row[3] for row in after),
        'arrives_s': arrives, 'warned_s': got, 'clear_s': clear,
        'spare_ms': None if None in (arrives, clear) else 1000 * (arrives - clear),
        'caught': response == 'dodge' and arrives is not None and (clear is None or clear > arrives),
        'paused_s': follower.paused_s, 'climb_m': follower.clear_z - center[2],
        'downwind_end_cm': 100 * after[-1][2]}


def fly_case(one):
    return one | fly(**one)


def fly_all(cases):
    """Fly every case, several at a time."""
    with ProcessPoolExecutor() as workers:
        return list(workers.map(fly_case, cases, chunksize=8))


def every(seeds, **lists):
    """Every combination of the lists, for seeds 1 to seeds."""
    names = list(lists)
    return [case(seed=seed, **dict(zip(names, values)))
            for values in itertools.product(*lists.values()) for seed in range(1, seeds + 1)]


def average(rows, name, **where):
    found = [row[name] for row in rows if all(row.get(k) == v for k, v in where.items())]
    found = [value for value in found if value is not None]
    return fmean(found) if found else math.nan


# ---------- The questions ----------

WINDS = (1.5, 2.0, 2.5, 3.0)
GUSTS = ('G-fast', 'G-slow', 'G-asym')
SPACINGS = {'main': 1.50, 'near': 0.75}
DELAYS = (0, 100, 200, 300, 400, 500, 600)
WINDOWS_S = (0.05, 0.10, 0.25, 0.50, 1.00)
# What if a guess is wrong? Each line changes one thing, at 2 m/s and 1.50 m.
WHAT_IFS = {
    'as guessed': {},
    'wind pushes half as hard': {'sim__wind_push_per_s': 0.4},
    'the gust moves at 60% of its wind speed': {'front_share': 0.6},
    'simple climb (only send the new height)': {'gentle': True},
    'climbs at most 0.5 m/s': {'climb_m_s': 0.5},
    'climbs at up to 2 m/s': {'climb_m_s': 2.0},
    'line at the middle of the fans, 0.95 m high': {'positions__follower_height_m': 0.95},
}


def tune(seeds=10):
    """Pick the brace on the tuning gust only, before looking at any other gust."""
    choices = list(itertools.product((0.5, 1.0, 1.5, 2.0, 3.0), (0, 100, 200, 300, 400, 500)))
    rows = fly_all([case('brace', gust='G-med', seed=1000 + n, warning_response__start_early_ms=early,
                         warning_response__lean_deg_per_m_s=lean)
                    for lean, early in choices for n in range(seeds)])
    best = [(fmean(row['average_cm'] for row in rows[i * seeds:(i + 1) * seeds]), *choice)
            for i, choice in enumerate(choices)]
    return sorted(best)


def table(title, heads, rows):
    wide = [max(len(str(row[i])) for row in [heads] + rows) for i in range(len(heads))]
    print('\n' + title)
    for row in [heads] + rows:
        print('  ' + '  '.join(str(cell).ljust(width) for cell, width in zip(row, wide)))


def percent(share):
    return 'none' if math.isnan(share) else '%d%%' % round(100 * share)


def compare(seeds):
    """Everything main() prints. Returns the gusts for the picture, and every gust."""
    first = fly_all(every(seeds, response=RESPONSES, wind=WINDS, gust=GUSTS,
                          spacing=list(SPACINGS)))
    lines = []
    for spacing, gust, wind in itertools.product(SPACINGS, GUSTS, WINDS):
        at = dict(spacing=spacing, gust=gust, wind=wind)
        late = average(first, 'caught', response='dodge', **at)
        felt = [average(first, 'wind_felt_m_s', response=r, **at) for r in RESPONSES]
        lines.append(['%.2f m' % SPACINGS[spacing], gust, wind, percent(late),
                      '%.0f ms' % average(first, 'spare_ms', response='dodge', **at),
                      percent(felt[2] / felt[0])]
                     + ['%.1f / %.0f' % (average(first, 'average_cm', response=r, **at),
                                         average(first, 'peak_cm', response=r, **at))
                        for r in RESPONSES]
                     + ['%.0f' % average(first, 'downwind_peak_cm', response='dodge', **at)])
    table('NO ADDED DELAY. Distance off the line in cm, average / peak. Height counts.',
          ['gap', 'gust', 'wind m/s', 'dodge too late', 'time to spare', 'wind it still feels',
           *RESPONSES, 'dodge, downwind only'], lines)

    sweep = fly_all(every(seeds, response=('brace', 'dodge'), wind=WINDS, gust=('G-slow',),
                          spacing=list(SPACINGS), delay=DELAYS[1:]))
    with_0 = sweep + [row for row in first if row['gust'] == 'G-slow']
    for spacing, metres in SPACINGS.items():
        table('ADDED DELAY, G-slow, %.2f m. Dodge too late, then wind it still feels' % metres,
              ['wind m/s'] + ['%d ms' % d for d in DELAYS],
              [[wind] + ['%s, %s' % (
                  percent(average(with_0, 'caught', response='dodge', wind=wind, spacing=spacing,
                                  delay=d)),
                  percent(average(with_0, 'wind_felt_m_s', response='dodge', wind=wind,
                                  spacing=spacing, delay=d)
                          / average(first, 'wind_felt_m_s', response='nothing', wind=wind,
                                    spacing=spacing, gust='G-slow'))) for d in DELAYS]
               for wind in WINDS])
        table('ADDED DELAY, G-slow, %.2f m. Brace, average cm off the line' % metres,
              ['wind m/s', 'no warning'] + ['%d ms' % d for d in DELAYS],
              [[wind, '%.1f' % average(first, 'average_cm', response='nothing', wind=wind,
                                       spacing=spacing, gust='G-slow')]
               + ['%.1f' % average(with_0, 'average_cm', response='brace', wind=wind,
                                   spacing=spacing, delay=d) for d in DELAYS] for wind in WINDS])

    windows = fly_all(every(seeds, response=('dodge', 'brace'), wind=WINDS, gust=('G-fast', 'G-slow'), window_s=WINDOWS_S))
    for gust in ('G-fast', 'G-slow'):
        lines = []
        for wind, window in itertools.product(WINDS, WINDOWS_S):
            at = dict(gust=gust, wind=wind, window_s=window, response='dodge')
            mine = [r for r in windows if all(r[k] == v for k, v in at.items())]
            left = [1000 * (r['arrives_s'] - r['warned_s']) for r in mine
                    if r['warned_s'] is not None]
            lines.append([wind, '%.2f s' % window,
                          percent(fmean(r['warned_s'] is None for r in mine)),
                          '%.0f ms' % fmean(left) if left else '-', percent(average(mine, 'caught')),
                          '%.1f' % average(windows, 'average_cm', **at | {'response': 'brace'}),
                          '%.1f' % average(first, 'average_cm', response='nothing', gust=gust,
                                           wind=wind, spacing='main')])
        table('HOW LONG THE SCOUT AVERAGES THE WIND, %s, 1.50 m' % gust,
              ['wind m/s', 'window', 'never warned', 'warning before the gust', 'dodge too late',
               'brace, average cm', 'no warning, average cm'], lines)

    others, lines = [], []
    for name, change in WHAT_IFS.items():
        rows = fly_all([case(r, wind=2.0, seed=n + 1, **change)
                        for r in RESPONSES for n in range(seeds)])
        others += rows
        lines.append([name, '%.2f m' % average(rows, 'climb_m'),
                      percent(average(rows, 'caught', response='dodge')),
                      percent(average(rows, 'wind_felt_m_s', response='dodge')
                              / average(rows, 'wind_felt_m_s', response='nothing'))]
                     + ['%.1f' % average(rows, 'average_cm', response=r) for r in RESPONSES])
    table('WHAT IF A GUESS IS WRONG? G-slow, 2 m/s, 1.50 m. Average cm off the line',
          ['change', 'climb', 'dodge too late', 'wind it still feels', *RESPONSES], lines)

    alarms = fly_all([case(r, wind=2.0, seed=n + 1, false_alarm=True)
                      for r in RESPONSES for n in range(seeds)])
    table('A FALSE ALARM: a warning, but no gust. 2 m/s, 1.50 m',
          ['response', 'average cm', 'peak cm', 'seconds lost'],
          [[r] + ['%.1f' % average(alarms, name, response=r)
                  for name in ('average_cm', 'peak_cm', 'paused_s')] for r in RESPONSES])
    return first, first + sweep + windows + others + alarms


def draw(rows, file):
    """Two pictures side by side: does the dodge get out in time, and what each choice costs."""
    import matplotlib
    matplotlib.use('Agg')          # draw to a file, no window
    import matplotlib.pyplot as plt
    ink, quiet = '#1a1a1a', '#666666'
    color = {'nothing': '#257de0', 'brace': '#f47230', 'dodge': '#00b894'}
    plain = [r for r in rows if r['gust'] == 'G-slow']
    figure, (left, right) = plt.subplots(1, 2, figsize=(13, 5.2))
    for (spacing, metres), line in zip(SPACINGS.items(), ('-', '--')):
        spare = [average(plain, 'spare_ms', response='dodge', spacing=spacing, wind=wind)
                 for wind in WINDS]
        left.plot(WINDS, spare, line, color=color['dodge'], lw=2, marker='o', ms=8)
        left.annotate('%.2f m apart' % metres, (WINDS[0], spare[0]), (10, 4),
                      textcoords='offset points', color=ink)
    left.axhline(0, color=quiet, lw=1)
    left.set_title('Time to spare when the follower is out of the wind', loc='left', color=ink)
    left.set_ylabel('milliseconds. Below zero: the gust got there first', color=quiet)
    left.set_xlabel('wind (m/s)', color=quiet)
    left.set_xticks(WINDS)
    left.margins(x=0.08, y=0.15)
    for n, response in enumerate(RESPONSES):
        tall = [average(plain, 'average_cm', response=response, spacing='main', wind=w)
                for w in WINDS]
        bars = right.bar([i + (n - 1) * 0.27 for i in range(len(WINDS))], tall, 0.25,
                         color=color[response], label=response)
        right.bar_label(bars, fmt='%.1f', color=ink, fontsize=9, padding=2)
    right.set_xticks(range(len(WINDS)), WINDS)
    right.set_xlabel('wind (m/s), 1.50 m apart', color=quiet)
    right.set_ylabel('cm, averaged over 6 s', color=quiet)
    right.set_title('Average distance off the line, height counted', loc='left', color=ink)
    right.legend(frameon=False, loc='upper left', ncol=3)
    right.margins(y=0.18)
    for ax in (left, right):
        ax.spines[['top', 'right']].set_visible(False)
        ax.grid(axis='y', color='#e6e6e6', lw=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(colors=quiet)
    figure.suptitle('SIMULATED, with guessed wind and motion. An idea, not a result. '
                    'The 0.8 s gust, no added delay', x=0.01, ha='left', weight='bold', color=ink)
    figure.tight_layout()
    figure.savefig(file, dpi=160, facecolor='white')
    plt.close(figure)
    return file


def main(words=None):
    parser = argparse.ArgumentParser(description='Dodge or brace? An idea, in simulation only.')
    parser.add_argument('--seeds', type=int, default=12, help='gusts for each condition')
    parser.add_argument('--tune', action='store_true', help='only tune the brace on G-med')
    parser.add_argument('--out', default='sim_runs', help='folder for the table and the picture')
    args = parser.parse_args(words)
    print('SIMULATED, WITH GUESSED WIND AND MOTION. An idea, not in the approved plan. Not a result.')
    if args.tune:
        for cm, lean, early in tune(args.seeds)[:8]:
            print('  %.2f cm: %.1f degrees for each m/s, starting %d ms early' % (cm, lean, early))
        return 0
    first, rows = compare(args.seeds)
    os.makedirs(args.out, exist_ok=True)
    file = os.path.join(args.out, 'SIM-dodge.csv')
    with open(file, 'w', newline='') as f:
        writer = csv.DictWriter(f, list(dict.fromkeys(name for row in rows for name in row)))
        writer.writeheader()
        writer.writerows(rows)
    print('\nEvery gust is in %s, the picture in %s'
          % (file, draw(first, os.path.join(args.out, 'SIM-dodge.png'))))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
