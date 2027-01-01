"""When does a scout warning help the follower, and when does it come too late?

    python -m sim.warning_map                     the map, the tables and the charts, in sim_runs/
    python -m sim.warning_map --quick             the same with fewer pretend gusts, to try it out
    python -m sim.warning_map --freeze v1         saves the dated prediction. Only with measured numbers
    python -m sim.warning_map --show predictions/v1.json --flights analysis_out/gusts_measured.csv
                                                  lays real flights over the saved prediction

It flies pretend gusts with our real controller, warning and arrival time code, over wind speeds,
both spacings and every added delay in the approved plan. Each gust is flown twice with the same
luck, with and without the warning, so the difference can only come from the warning.

The numbers about wind, drone and radio come from sim/warning_map_inputs.toml. They are GUESSES until
Phase 0, so today this is a PLACEHOLDER: never use its output as a result or as the prediction.

The approved plan asks for one number before the main tests: the added delay where the benefit
should reach zero. --freeze works that out from measured numbers and saves it with its date.
"""

import argparse
import csv
import datetime
import functools
import itertools
import json
import math
import os
import random
import tempfile
import tomllib
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from statistics import fmean

from analysis.results import october_crossing
from control.freeze import NotFrozen, fingerprint
from control.pretend_gust import FollowerInSim, pretend_training
from flight.paths import FAR_AWAY_LAPS, make_laps
from shared.coordinates import flap_distance_from_x, follower_spot, scout_spot
from shared.settings import load
from shared.warning import DelayQueue
from sim.pretend_drones import STEP_US, PretendFollower, PretendScout, pid_stand_in
from sim.run_gust import sim_settings
from sim.wind import FanWall
from sim.world import Link, World

INPUTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'warning_map_inputs.toml')
STEP_S = STEP_US / 1e6
GUST_AT_S = 3.0              # the flaps start to open. The drones settle before that
WINDS = (1.5, 2.0, 2.5, 3.0, 3.5)          # m/s at the scout spot
SPACINGS = {'main': 1.50, 'near': 0.75}    # m
TESTS = {'pid': ('T1', 'T2'), 'learning': ('T4', 'T5')}    # without and with the scout warning
# The warning lean is tuned the way the plan says: on G-med only, with PID, before any other gust.
LEANS = (0.25, 0.5, 1.0, 1.5, 2.0, 3.0)    # degrees for each m/s of wind
EARLY_MS = (0, 100, 200, 300, 400, 600)
TUNING_SEED = 9000           # so the tuning never sees a gust that is counted
# These can be unknown today. A frozen prediction needs the real ones.
NEEDED_TO_FREEZE = ('analysis.delay_sweep_gust', 'warning_response.lean_deg_per_m_s',
                    'warning_response.start_early_ms', 'learning.learn_rate',
                    'learning.speed_pull', 'learning.ignore_below_m_s', 'learning.forget_per_s')
PLACEHOLDER = 'PLACEHOLDER: SIMULATED, FROM GUESSED NUMBERS'
fitted = None                # the learning controller's starting numbers, set by start_worker


# ---------- The numbers it starts from ----------

def read_inputs(file=INPUTS_FILE):
    with open(file, 'rb') as f:
        inputs = tomllib.load(f)
    for name, one in inputs.items():
        if not one['low'] <= one['middle'] <= one['high']:
            raise ValueError('%s: middle has to be between low and high' % name)
        if not one['where'].startswith(('GUESS: ', 'measured: ')):
            raise ValueError('%s: where has to start with "GUESS: " or "measured: "' % name)
    return inputs


def middle(inputs):
    return {name: one['middle'] for name, one in inputs.items()}


def draw_worlds(inputs, count, seed=2027):
    """Sets of numbers that could all be true. Each number is spread evenly over its range."""
    dice, columns = random.Random(seed), {}
    for name, one in inputs.items():
        places = [(i + dice.random()) / count for i in range(count)]
        dice.shuffle(places)
        columns[name] = [one['low'] + p * (one['high'] - one['low']) for p in places]
    return [{name: column[i] for name, column in columns.items()} for i in range(count)]


# ---------- One pretend gust ----------

class WindHere:
    """The pretend wind, made stronger or weaker at one drone to fit the wind measured there."""

    def __init__(self, wall, times):
        self.wall = wall
        self.times = times / wall.world.settings.get('sim.wind_at_flaps_m_s')

    def wind_vector(self, *place):
        return [self.times * part for part in self.wall.wind_vector(*place)]


class ScoutWind:
    """The scout's wind estimate: off by a share, noisy, and averaged over the last readings."""

    def __init__(self, world, numbers):
        readings = max(1, round(numbers['wind_window_ms'] / 1000 / STEP_S))
        self.dice, self.numbers = world.random, numbers
        self.last = deque([0.0] * readings, maxlen=readings)

    def __call__(self, drone):
        self.last.append(self.numbers['wind_reading_share'] * drone.wind
                         + self.dice.gauss(0, self.numbers['wind_reading_noise_m_s']))
        return max(0.0, fmean(self.last))


def on_real_path(settings):
    """Where a drone should be, from the real path code. The flaps open at the start of a lap, like
    in the real gust program (gust_schedule.flaps_open_at_lap_share = 0)."""
    paths = {}

    def spot_of(drone, now_us):
        if not drone.moves:
            return drone.center
        if drone.center not in paths:
            path = make_laps(settings, drone.center)
            later = 3 * path.lap_seconds
            paths[drone.center] = path, later + path.seconds_to_lap_start(later) - GUST_AT_S
        path, starts = paths[drone.center]
        return path.spot(now_us / 1e6 + starts, FAR_AWAY_LAPS)
    return spot_of


def fly(numbers, test, gust, spacing, delay, seed, lean=None, early=None, path=None):
    """Fly one gust. lean and early: the warning lean, or None for the one in the settings.
    With follower_wind_share at 0 the scout still warns, but no gust ever reaches the follower."""
    changes = {
        'run.test': test, 'run.gust_type': gust, 'run.spacing': spacing, 'run.random_seed': seed,
        'run.path': path or load().get('run.path'),
        'sim.lean_strength': 0.0,        # our own warning response instead of the stand-in
        'sim.front_speed_m_s': numbers['front_speed_share'] * numbers['wind_at_scout_m_s'],
        'sim.rise_ms': numbers['rise_ms'], 'sim.flap_opening_ms': numbers['flap_opening_ms'],
        'sim.swirl_middle_share': numbers['swirl_share'],
        'sim.wind_push_per_s': numbers['wind_push_per_s'], 'sim.lean_lag_ms': numbers['lean_lag_ms'],
        'sim.radio_delay_ms': numbers['radio_hop_ms'], 'sim.radio_jitter_ms': 0.0,
        'sim.control_loop_delay_ms': numbers['loop_delay_ms'],
        'warning.detect_above_m_s': numbers['detect_above_m_s'],
        'warning.watch_before_sending_ms': numbers['watch_before_sending_ms']}
    if lean is not None:
        changes |= {'warning_response.lean_deg_per_m_s': lean,
                    'warning_response.start_early_ms': early}
    settings = sim_settings(changes)
    settings.get = get = functools.cache(settings.get)      # the same few are read 1000s of times
    world = World(settings, seed)
    wall = FanWall(world)
    for fan in wall.percent:
        wall.percent[fan] = get('run.fan_percent')
    # Make the pretend wind stronger or weaker, so both spots get the wind they should
    spots = scout_spot(settings), follower_spot(settings.changed({'run.spacing': 'main'}))
    shares = [wall._share_of_full(flap_distance_from_x(settings, x), y, z) for x, y, z in spots]
    for row, column in wall.percent:
        if row in get('gusts.%s.rows_off' % gust):
            wall.percent[row, column] = 0
    spot_of = on_real_path(settings)

    class Scout(PretendScout):
        _spot = spot_of

    class Follower(PretendFollower):
        _spot = spot_of

    follower_wind = numbers['follower_wind_share'] * numbers['wind_at_scout_m_s']
    released = []
    follower = Follower(
        world, WindHere(wall, follower_wind / shares[1]),
        'follower', follower_spot(settings), True,
        FollowerInSim(settings, fitted, lambda *event: None), queue=DelayQueue(delay),
        on_release=lambda warning, arrival: released.append(world.now_us / 1e6))
    # The scout warns in every test, and the message goes scout, computer, follower. Without a
    # warning in the test, the follower's controller ignores it. So both flights get the same luck.
    last = Link(world, 'radio', follower.receive_warning).send
    scout = Scout(world, WindHere(wall, numbers['wind_at_scout_m_s'] / shares[0]), 'scout',
                  scout_spot(settings), get('run.scout_moves'), pid_stand_in,
                  estimator=ScoutWind(world, numbers),
                  send_warning=Link(world, 'radio', last).send)
    for drone in (scout, follower):      # clock errors are tested in sim.run_gust, not here
        drone.match.add([(0, drone.clock.now_us(), 0)])

    zero = GUST_AT_S + numbers['flap_opening_ms'] / 1000     # time zero: the flap switch closes
    world.after(GUST_AT_S * 1e6, lambda: wall.move_flaps(1))
    world.after(GUST_AT_S * 1e6 + get('gusts.%s.open_ms' % gust) * 1000, lambda: wall.move_flaps(0))
    off = []

    def note():
        if world.now_us / 1e6 > zero:
            off.append([follower.position[i] - follower.spot[i] for i in (0, 1)])
    world.every(STEP_US, note)
    world.run_for((zero + get('analysis.window_s')) * 1e6)
    far = [math.hypot(*one) for one in off]
    return {'average_cm': 100 * fmean(far), 'peak_cm': 100 * max(far), 'off': off,
            'warned': bool(released),
            'lead_ms': 1000 * (gust_arrives(settings, wall, follower) - released[0])
            if released else math.nan}


def gust_arrives(settings, wall, follower):
    """When half of the gust's rise has reached the follower, in s. The follower is never told."""
    opened = []
    for step in range(round(settings.get('analysis.window_s') / STEP_S)):
        now = GUST_AT_S + step * STEP_S
        x = follower._spot(now * 1e6)[0]
        left = now - flap_distance_from_x(settings, x) / settings.get('sim.front_speed_m_s')
        rise = settings.get('sim.rise_ms') / 1000
        opened.append((now, fmean(wall.flaps_open(1e6 * (left - rise * i / 5)) for i in range(5))))
    half = max(share for _, share in opened) / 2
    return next(now for now, share in opened if share >= half)


# ---------- Many pretend gusts ----------

def start_worker(learned):
    global fitted
    fitted = learned


def tune(numbers, seeds):
    """The warning lean that works best on G-med. Nothing else may be used to pick it."""
    def score(lean, early):
        return fmean(fly(numbers, 'T2', 'G-med', 'main', 0, TUNING_SEED + n, lean, early)['average_cm']
                     for n in range(seeds))
    return min((score(lean, early), lean, early) for lean in LEANS for early in EARLY_MS)[1:]


def pushed_cm(flown, calm):
    """How far the gust moved it, on average: the distance from where the same drone would have been
    at the same moment with no gust and no warning. It leaves out the wobble every lap has."""
    return 100 * fmean(math.dist(a, b) for a, b in zip(flown['off'], calm['off']))


def sweep(job):
    """Every added delay for one set of numbers. Returns one row for each, averaged over the gusts."""
    numbers, controller, gust, spacing, delays, seeds, brace = job
    none, scout = TESTS[controller]
    luck = range(1, seeds + 1)
    calm = [fly(numbers | {'follower_wind_share': 0.0}, none, gust, spacing, 0, n, *brace)
            for n in luck]
    without = [fly(numbers, none, gust, spacing, 0, n, *brace) for n in luck]
    rows = []
    for delay in delays:
        warned = [fly(numbers, scout, gust, spacing, delay, n, *brace) for n in luck]
        cm, peak = ([fmean(f[name] for f in flown) for flown in (without, warned)]
                    for name in ('average_cm', 'peak_cm'))
        push = [fmean(map(pushed_cm, flown, calm)) for flown in (without, warned)]
        lead = [f['lead_ms'] for f in warned if f['warned']]
        rows.append({
            'wind_m_s': numbers['wind_at_scout_m_s'], 'controller': controller, 'gust': gust,
            'spacing': spacing, 'delay_ms': delay, 'calm_cm': fmean(f['average_cm'] for f in calm),
            'no_warning_cm': cm[0], 'warning_cm': cm[1], 'benefit_cm': cm[0] - cm[1],
            'no_warning_peak_cm': peak[0], 'warning_peak_cm': peak[1],
            'no_warning_pushed_cm': push[0], 'warning_pushed_cm': push[1],
            'lead_ms': fmean(lead) if lead else math.nan, 'warned_share': len(lead) / seeds,
            'lean_deg_per_m_s': brace[0], 'start_early_ms': brace[1]})
    return rows


def percent(row, measure=''):
    """Error removed by the warning, in percent. measure: '' for the approved one, or 'pushed_'."""
    return 100 * (1 - row['warning_%scm' % measure] / row['no_warning_%scm' % measure])


def smallest_seen(numbers, settings):
    """The smallest benefit, in percent, that one test of 80 gusts against 80 can reliably show.
    The same sum as analysis.phase0.gust_spread."""
    return 280 * numbers['gust_to_gust_spread'] * math.sqrt(
        2 / settings.get('gusts_needed.per_condition'))


def crossing(rows, smallest):
    """(the added delay where the benefit reaches zero, or None, and why not).

    Worked out the way the approved plan says: a straight line between the two tested delays
    around it. Like the analysis, it gives none if there is no clear benefit to begin with."""
    rows = sorted(rows, key=lambda r: r['delay_ms'])
    if percent(rows[0]) < smallest:
        return None, 'benefit too small to start with'
    found = float(october_crossing([r['delay_ms'] for r in rows], [r['benefit_cm'] for r in rows]))
    return (None, 'still helps at %d ms' % rows[-1]['delay_ms']) if math.isnan(found) else (found, '')


def tune_job(job):
    return tune(*job)


def predict(inputs, learned, seeds, draws, winds=WINDS):
    """Fly everything. Returns (rows of the map, rows of the draws), ready to save."""
    settings = load()
    gusts = settings.get('analysis.primary_gusts')
    delays = settings.get('warning.allowed_added_delays_ms')
    now = middle(inputs)
    worlds = [now | {'wind_at_scout_m_s': wind} for wind in sorted({*winds, now['wind_at_scout_m_s']})]
    others = draw_worlds(inputs, draws)
    response = ['warning_response.lean_deg_per_m_s', 'warning_response.start_early_ms']
    with ProcessPoolExecutor(initializer=start_worker, initargs=(learned,)) as workers:
        if any(settings.is_unknown(name) for name in response):
            braces = list(workers.map(tune_job, [(w, 2) for w in worlds] + [(w, 1) for w in others]))
        else:                            # already chosen on real G-med gusts
            braces = [tuple(map(settings.get, response))] * (len(worlds) + len(others))
        jobs = [(w, c, g, s, delays, seeds, brace) for w, brace in zip(worlds, braces)
                for c in TESTS for g in gusts for s in SPACINGS]
        more = [(w, c, g, 'main', delays, 1, brace) for w, brace in zip(others, braces[len(worlds):])
                for c in TESTS for g in gusts]
        flown = list(workers.map(sweep, jobs + more))
    rows = [row for one in flown[:len(jobs)] for row in one]
    drawn = [row | {'draw': i // (len(TESTS) * len(gusts))}
             for i, one in enumerate(flown[len(jobs):]) for row in one]
    for row in drawn:                    # so a table can show what each draw started from
        row['numbers'] = others[row['draw']]
    return rows, drawn


def pick(rows, **where):
    return [r for r in rows if all(r[k] == v for k, v in where.items())]


def learned_numbers(settings):
    """The learning controller's fitted numbers, or ones fitted to pretend flights (about 15 s)."""
    file = settings.get('learning.fitted_file')
    if file == 'none':
        with tempfile.TemporaryDirectory() as folder:
            return pretend_training(folder)[0]
    with open(file) as f:
        return json.load(f)


# ---------- Freezing the prediction ----------

SAME_IN_SETTINGS = {'detect_above_m_s': 'warning.detect_above_m_s',
                    'watch_before_sending_ms': 'warning.watch_before_sending_ms',
                    'radio_hop_ms': 'warning.radio_hop_ms'}


def check_measured(inputs, settings, learned):
    """Stop unless everything the prediction stands on was really measured."""
    wrong = ['%s is still a guess' % name for name, one in inputs.items()
             if one['from_phase_0'] and not one['where'].startswith('measured: ')]
    wrong += ['%s is unknown in shared/settings.toml' % name
              for name in (*NEEDED_TO_FREEZE, *SAME_IN_SETTINGS.values()) if settings.is_unknown(name)]
    wrong += ['%s is %s here and %s in shared/settings.toml' % (
        name, inputs[name]['middle'], settings.get(there))
        for name, there in SAME_IN_SETTINGS.items()
        if not settings.is_unknown(there) and settings.get(there) != inputs[name]['middle']]
    if learned is None or learned['simulated']:
        wrong.append('the learning controller has no numbers fitted to real flights')
    if wrong:
        raise NotFrozen('STOPPED, nothing was saved. A prediction needs measured numbers:\n  '
                        + '\n  '.join(wrong))


def freeze(version, inputs, rows, drawn, settings, learned, folder='predictions'):
    """Save the dated prediction. Refuses guesses, and never writes over an older one."""
    check_measured(inputs, settings, learned)
    gust, now = settings.get('analysis.delay_sweep_gust'), middle(inputs)
    smallest = smallest_seen(now, settings)
    mine = dict(controller='learning', gust=gust, spacing='main')     # the plan's delay sweep
    value, why_not = crossing(pick(rows, wind_m_s=now['wind_at_scout_m_s'], **mine), smallest)
    found = [crossing(pick(drawn, draw=i, **mine), smallest)[0]
             for i in sorted({r['draw'] for r in drawn})]
    contents = {
        'version': version, 'frozen_on': datetime.datetime.now().astimezone().isoformat('T', 'minutes'),
        'what': 'A prediction from a simulation that starts from measured numbers. Not a result.',
        'delay_sweep_gust': gust, 'predicted_crossing_ms': value, 'why_no_crossing': why_not,
        'crossing_in_each_draw_ms': found, 'smallest_benefit_80_gusts_can_show_percent': smallest,
        'inputs': inputs, 'learned': learned,
        'settings': {name: settings.group(name) for name in (
            'gusts', 'positions', 'paths', 'pid', 'controller', 'learning', 'warning',
            'warning_response', 'analysis', 'sim')} | {'run.path': settings.get('run.path')},
        'map': rows, 'draws': drawn}
    contents = json.loads(json.dumps(contents))      # the same as it will be when read back
    contents['fingerprint'] = fingerprint(contents)
    os.makedirs(folder, exist_ok=True)
    file = os.path.join(folder, version + '.json')
    with open(file, 'x') as f:           # 'x' stops if the file exists
        json.dump(contents, f, indent=1)
    return file, contents


def load_prediction(file):
    with open(file) as f:
        contents = json.load(f)
    if contents.get('fingerprint') != fingerprint(contents):
        raise NotFrozen('STOPPED: %s was changed after it was frozen.' % file)
    return contents


# ---------- Real flights to lay over it ----------

def read_flights(file):
    """Benefit of the scout warning in real gusts, from the analysis's gusts_measured.csv."""
    groups = {}
    with open(file, newline='') as f:
        for r in csv.DictReader(f):
            key = r['controller'], r['gust'], r['spacing'], r['warning'], int(float(r['delay_ms']))
            groups.setdefault(key, []).append(float(r['average_cm']))
    points = []
    for (controller, gust, spacing, warning, delay), values in sorted(groups.items()):
        without = groups.get((controller, gust, spacing, 'none', 0))
        if warning == 'scout' and without:
            points.append({'controller': controller, 'gust': gust, 'spacing': spacing,
                           'delay_ms': delay, 'gusts': len(values),
                           'percent': 100 * (1 - fmean(values) / fmean(without))})
    return points


# ---------- Tables and charts ----------

CALLED = {'pid': 'Standard controller (PID)', 'learning': 'Learning controller'}
GUST = {'G-fast': '0.12 s gust', 'G-slow': '0.8 s gust', 'G-asym': 'lopsided gust'}


def table(title, heads, rows):
    rows = [[str(cell) for cell in row] for row in [heads] + rows]
    wide = [max(map(len, column)) for column in zip(*rows)]
    return '\n'.join(['', title] + ['  ' + '  '.join(cell.ljust(w) for cell, w in zip(row, wide))
                                    for row in rows])


def spread(values):
    """Middle value, and the range that holds 9 in 10."""
    values = sorted(values)
    def at(share):
        return values[round(share * (len(values) - 1))]
    return at(0.5), at(0.05), at(0.95)


def tables(inputs, rows, drawn, settings):
    now, gusts = middle(inputs), settings.get('analysis.primary_gusts')
    wind, smallest = now['wind_at_scout_m_s'], smallest_seen(now, settings)
    delays = settings.get('warning.allowed_added_delays_ms')
    out, first = [], []
    conditions = [(c, g, s) for c in TESTS for g in gusts for s in SPACINGS]
    for c, g, s in conditions:
        mine = pick(rows, wind_m_s=wind, controller=c, gust=g, spacing=s)
        value, why = crossing(mine, smallest)
        first.append([c, g, '%.2f m' % SPACINGS[s]] + ['%.0f%%' % percent(r) for r in mine]
                     + ['%.0f ms' % mine[0]['lead_ms'], why or '%.0f ms' % value])
    out.append(table('ERROR REMOVED BY THE WARNING at %g m/s, for each added delay. The approved '
                     'measure: average distance from the commanded spot, 0 to 4 s' % wind,
                     ['controller', 'gust', 'spacing'] + ['%d ms' % d for d in delays]
                     + ['head start with no added delay', 'benefit reaches zero'], first))
    out.append('  One test of 80 gusts against 80 can reliably show a benefit of about %.0f%% or '
               'more.' % smallest)
    lines = []
    for c, g, s in conditions:
        r = pick(rows, wind_m_s=wind, controller=c, gust=g, spacing=s, delay_ms=0)[0]
        lines.append([c, g, '%.2f m' % SPACINGS[s]] + ['%.2f' % r[k] for k in (
            'calm_cm', 'no_warning_cm', 'warning_cm', 'no_warning_pushed_cm', 'warning_pushed_cm')])
    out.append(table('WHERE THE ERROR COMES FROM at %g m/s, no added delay, in cm' % wind,
                     ['controller', 'gust', 'spacing', 'no gust at all', 'gust', 'gust + warning',
                      'pushed by the gust', 'pushed, with warning'], lines))
    out.append('  "No gust at all" is how far it trails its moving path anyway. "Pushed" is the '
               'distance from where it\n  would have been at that moment with no gust. If the '
               'warning helps in one and hurts in the other, the\n  lean is hiding the trailing, '
               'not fighting the gust.')
    draws = sorted({r['draw'] for r in drawn})
    lines = []
    for c, g in itertools.product(TESTS, gusts):
        mine = [pick(drawn, draw=i, controller=c, gust=g) for i in draws]
        ends = [crossing(m, smallest_seen(m[0]['numbers'], settings)) for m in mine]
        found = [value for value, _ in ends if value is not None]
        push = spread([percent(m[0], 'pushed_') for m in mine])
        lines.append([c, g, '%.0f%% (%.0f to %.0f)' % spread([percent(m[0]) for m in mine]),
                      '%.0f%% (%.0f to %.0f)' % push]
                     + ['%d' % sum(why.startswith(start) for _, why in ends)
                        for start in ('benefit too small', 'still helps')]
                     + ['%d' % len(found), '%.0f ms (%.0f to %.0f)' % spread(found) if found else '-'])
    out.append(table('IF THE GUESSES ARE WRONG: %d sets of numbers, 1.50 m. Middle value, and the '
                     'range of 9 in 10' % len(draws),
                     ['controller', 'gust', 'benefit, no added delay', 'same, pushed only',
                      'too small to start', 'helps past 600 ms', 'reaches zero', 'at'], lines))
    lines = []
    for name in inputs:
        if name == 'gust_to_gust_spread':      # it doesn't change a flight
            continue
        cells = [name]
        for c in TESTS:
            mine = sorted(pick(drawn, controller=c, gust='G-slow', delay_ms=0),
                          key=lambda r: r['numbers'][name])
            third = max(1, len(mine) // 3)
            low, high = (fmean(map(percent, part)) for part in (mine[:third], mine[-third:]))
            cells += ['%.0f%%' % low, '%.0f%%' % high]
        lines.append((abs(float(cells[1][:-1]) - float(cells[2][:-1])), cells))
    out.append(table('WHICH GUESS MATTERS MOST: benefit for G-slow with no added delay, in the third '
                     'of the sets\nwhere that number is lowest and highest. Biggest first',
                     ['number', 'PID, low', 'PID, high', 'learning, low', 'learning, high'],
                     [cells for _, cells in sorted(lines, key=lambda one: -one[0])]))
    return '\n'.join(out)


def draw_map(rows, gust, title, file, points=(), wind=None):
    """Wind against added delay, colored by how much the warning helps."""
    from analysis.charts import INK, SOFT, plt
    from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
    color = LinearSegmentedColormap.from_list('helps', [
        (0, '#f47230'), (0.5, '#f6f6f4'), (0.8, '#6aa8ea'), (1, '#1d62b0')])
    norm = TwoSlopeNorm(0, -20, 30)
    winds = sorted({r['wind_m_s'] for r in rows})
    delays = sorted({r['delay_ms'] for r in rows})
    figure, panels = plt.subplots(2, 2, figsize=(11, 7.4), sharex=True, sharey=True,
                                  layout='constrained')
    for line, controller in zip(panels, TESTS):
        for ax, (spacing, metres) in zip(line, SPACINGS.items()):
            mine = {(r['wind_m_s'], r['delay_ms']): r for r in pick(
                rows, gust=gust, controller=controller, spacing=spacing)}
            grid = [[percent(mine[w, d]) for d in delays] for w in winds]
            shown = ax.pcolormesh(delays, range(len(winds)), grid, cmap=color, norm=norm,
                                  edgecolor='white', lw=2)
            for y, line_of in enumerate(grid):
                for d, value in zip(delays, line_of):
                    ax.text(d, y - 0.22, '%d%%' % round(value), ha='center', va='center', color=INK)
            late = [(mine[w, 0]['lead_ms'], y) for y, w in enumerate(winds)]
            ax.plot(*zip(*late), '--', color=INK, lw=2)
            ax.set_xlim(-50, delays[-1] + 50)
            ax.set_title('%s, drones %.2f m apart' % (CALLED[controller], metres))
            for p in points:
                if (p['controller'], p['spacing'], p['gust']) == (controller, spacing, gust):
                    ax.scatter(p['delay_ms'], winds.index(wind) + 0.2, s=430, c=[p['percent']],
                               cmap=color, norm=norm, edgecolor=INK, lw=1.5, zorder=5)
                    ax.text(p['delay_ms'], winds.index(wind) + 0.19, '%d%%' % round(p['percent']),
                            ha='center', va='center', fontsize=8, zorder=6)
            ax.set_yticks(range(len(winds)), ['%g' % w for w in winds])
            ax.tick_params(length=0)
            ax.spines[['left', 'bottom']].set_visible(False)
    for ax in panels[1]:
        ax.set_xlabel('added delay (ms)')
    for ax in panels[:, 0]:
        ax.set_ylabel('wind at the scout (m/s)')
    bar = figure.colorbar(shown, ax=panels, shrink=0.8, ticks=[-20, -10, 0, 10, 20, 30])
    bar.set_label('error removed by the warning: blue helps, white does nothing, orange hurts',
                  color=SOFT)
    figure.suptitle(title + '\nWhen does a warning help? %s. Right of the dashed line, the warning '
                    'comes after the gust' % GUST[gust].capitalize()
                    + ('.\nCircles are real flights' if points else ''),
                    x=0.01, ha='left', weight='bold')
    figure.savefig(file, dpi=160, facecolor='white')
    plt.close(figure)


def draw_ranges(rows, drawn, wind, smallest, title, file, points=()):
    """Benefit against added delay, with the range it could have if our numbers are off."""
    from analysis.charts import COLOR, GRID, INK, SOFT, plt
    gusts = list(dict.fromkeys(r['gust'] for r in rows))
    figure, panels = plt.subplots(2, len(gusts), figsize=(11, 6.4), sharex=True, sharey=True,
                                  layout='constrained')
    for line, controller in zip(panels, TESTS):
        for ax, gust in zip(line, gusts):
            mine = pick(rows, controller=controller, gust=gust, spacing='main', wind_m_s=wind)
            delays = [r['delay_ms'] for r in mine]
            ends = [spread([percent(r) for r in pick(
                drawn, controller=controller, gust=gust, delay_ms=d)])[1:] for d in delays]
            ax.fill_between(delays, *zip(*ends), color=COLOR['scout'], alpha=0.18, lw=0,
                            label='9 in 10 sets of possible numbers')
            ax.plot(delays, [percent(r) for r in mine], '-o', color=COLOR['scout'], lw=2, ms=6,
                    markeredgecolor='white', label='middle numbers, %g m/s' % wind)
            ax.axhline(0, color=SOFT, lw=1)
            ax.axhline(smallest, color=SOFT, lw=1, ls=':')
            here = [p for p in points if (p['controller'], p['gust'], p['spacing'])
                    == (controller, gust, 'main')]
            if here:
                ax.plot([p['delay_ms'] for p in here], [p['percent'] for p in here], 'o', ms=9,
                        color='#f47230', markeredgecolor=INK, label='real flights')
            ax.set_title('%s, %s' % ('PID' if controller == 'pid' else 'Learning', GUST[gust]))
            ax.grid(axis='y', color=GRID, lw=0.8)
    panels[1][0].text(600, smallest, 'smallest benefit 80 gusts can show', ha='right', va='bottom',
                      fontsize=8, color=SOFT)
    panels[0][-1].legend(loc='upper right', fontsize=8)
    for ax in panels[1]:
        ax.set_xlabel('added delay (ms)')
    for ax in panels[:, 0]:
        ax.set_ylabel('error removed (%)')
    figure.suptitle(title + '\nHow sure is it? Drones 1.50 m apart', x=0.01, ha='left',
                    weight='bold')
    figure.savefig(file, dpi=160, facecolor='white')
    plt.close(figure)


def save_rows(file, rows):
    rows = [{k: v for k, v in r.items() if k != 'numbers'} | r.get('numbers', {}) for r in rows]
    with open(file, 'w', newline='') as f:
        writer = csv.DictWriter(f, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main(words=None):
    parser = argparse.ArgumentParser(description='When does a warning help? In simulation only.')
    parser.add_argument('--inputs', default=INPUTS_FILE, help='the file with the numbers')
    parser.add_argument('--quick', action='store_true', help='fewer pretend gusts, to try it out')
    parser.add_argument('--gust', help='gust type on the map. Without it: the delay sweep gust')
    parser.add_argument('--out', default='sim_runs', help='folder for the tables and charts')
    parser.add_argument('--freeze', metavar='NAME', help='save the dated prediction')
    parser.add_argument('--show', metavar='FILE', help='draw a saved prediction again')
    parser.add_argument('--flights', metavar='FILE', help="real flights: the analysis's gusts_measured.csv")
    args = parser.parse_args(words)
    if args.flights and not args.show:
        parser.error('--flights needs --show. Real flights only go over a prediction saved before them')
    if args.freeze and args.quick:
        parser.error('a prediction needs the full run, not --quick')
    settings, points = load(), []
    os.makedirs(args.out, exist_ok=True)
    if args.show:
        saved = load_prediction(args.show)
        inputs, rows, drawn = saved['inputs'], saved['map'], saved['draws']
        gust = args.gust or saved['delay_sweep_gust']
        title = 'PREDICTION %s, saved %s. From a simulation, not a result' % (
            saved['version'], saved['frozen_on'][:10])
        points = read_flights(args.flights) if args.flights else []
    else:
        inputs, title = read_inputs(args.inputs), PLACEHOLDER
        if args.freeze:                  # stop before the long part if something is missing
            has_file = settings.get('learning.fitted_file') != 'none'
            check_measured(inputs, settings, learned_numbers(settings) if has_file else None)
        learned = learned_numbers(settings)
        rows, drawn = (predict(inputs, learned, 1, 12, (1.5, 3.5)) if args.quick
                       else predict(inputs, learned, 6, 100))
        # Until the team picks the delay sweep gust, show the one that moves the drone most
        unknown = settings.is_unknown('analysis.delay_sweep_gust')
        gust = args.gust or ('G-slow' if unknown else settings.get('analysis.delay_sweep_gust'))
        if args.freeze:
            file, saved = freeze(args.freeze, inputs, rows, drawn, settings, learned)
            title = 'PREDICTION %s. From a simulation, not a result' % args.freeze
            print('Saved %s. Commit it now, so its date can be checked.\nPredicted crossing: %s' % (
                file, saved['why_no_crossing'] or '%.0f ms. A person puts it in '
                'analysis.predicted_crossing_ms' % saved['predicted_crossing_ms']))
    wind = middle(inputs)['wind_at_scout_m_s']
    words = title + '\n' + tables(inputs, rows, drawn, settings)
    print(words)
    def place(name):
        return os.path.join(args.out, 'SIM-warning-map' + name)
    with open(place('.txt'), 'w') as f:
        f.write(words + '\n')
    save_rows(place('.csv'), rows)
    save_rows(place('-draws.csv'), drawn)
    draw_map(rows, gust, title, place('.png'), points, wind)
    draw_ranges(rows, drawn, wind, smallest_seen(middle(inputs), settings), title,
                place('-ranges.png'), points)
    print('\nTables and charts: %s*' % place(''))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except NotFrozen as why:
        raise SystemExit(str(why))
