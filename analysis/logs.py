"""Reads raw logs and lists what is wrong with them. It never changes a raw file.

A run is one folder, written by shared/gust_log.py. load_run() reads it, and
every problem it finds goes in run.problems in plain words.
"""

import csv
import hashlib
import json
import os
from collections import Counter, defaultdict, namedtuple

import numpy as np

from shared.gust_log import FILES, RUN_NAME

# One condition: every gust with the same five things belongs together.
Condition = namedtuple('Condition', 'controller warning delay_ms gust spacing')
Problem = namedtuple('Problem', 'run gust_number what')
DELAY_OFF_BY_MS = 50      # an added delay is right within this much. The tested ones are 100 apart
OPEN_OFF_BY_MS = 60       # the same for how long the flaps stayed open
SLOWEST_READING_MS = 200  # readings that seem to travel longer than this mean a clock drifted

SAMPLE_NUMBERS = ['x_m', 'y_m', 'z_m', 'command_x_m', 'command_y_m', 'command_z_m',
                  'command_roll_deg', 'command_pitch_deg', 'pitch_deg', 'battery_v',
                  'motor1', 'motor2', 'motor3', 'motor4', 'wind_estimate_m_s',
                  'arrival_time_shared_us']
GUST_MUST_HAVE = ['flight_number', 'gust_number', 'test', 'controller', 'warning',
                  'added_delay_ms', 'gust_type', 'gust_open_ms', 'spacing_m', 'path',
                  'block_number', 'scout_battery_id', 'follower_battery_id',
                  'scout_battery_v', 'follower_battery_v', 'flap_command_shared_us', 'valid']
# Settings that must stay the same through all main trials.
FROZEN = ['gusts', 'limits', 'battery', 'positions', 'paths', 'warning', 'analysis',
          'pid', 'controller', 'learning', 'warning_response', 'estimator']
# The plan keeps the flight path the same within a comparison, so these can't differ either.
FROZEN_RUN = ['path', 'fan_pattern', 'fan_percent', 'warning_route', 'scout_moves']
# These may have to change, for example after a crash. The checker says so, and a person decides.
WORTH_KNOWING = ['scout_drone', 'follower_drone', 'frozen_file']


def number(text):
    """Text to a number. An empty box or nonsense becomes nan, 'not a number'."""
    try:
        return float(text)
    except (TypeError, ValueError):
        return np.nan


class Run:
    def __init__(self, folder):
        self.folder = folder
        self.name = os.path.basename(os.path.normpath(folder))
        self.problems = []
        self.settings = {}
        self.gusts, self.events, self.clocks = [], [], []
        self.samples = {}      # (gust number, drone) -> {column: array}, sorted by time
        self.wind = {}         # gust number -> {column: array}, sorted by time

    def problem(self, what, gust_number=''):
        self.problems.append(Problem(self.name, gust_number, what))

    @property
    def simulated(self):
        """True if any part of this run says it is pretend data."""
        return 'SIM' in self.name or any(g.get('simulated') != '0' for g in self.gusts)


def find_runs(folder):
    """Every run folder inside a folder, in order."""
    found = [os.path.join(place, name) for place, names, _ in os.walk(folder)
             for name in names if RUN_NAME.fullmatch(name)]
    if RUN_NAME.fullmatch(os.path.basename(os.path.normpath(folder))):
        found.append(folder)
    return sorted(found, key=os.path.basename)


def read_rows(run, name):
    """The header and rows of one file. A damaged row is left out and reported."""
    file = os.path.join(run.folder, name + '.csv')
    if not os.path.exists(file):
        run.problem('%s.csv is missing' % name)
        return FILES[name], []
    with open(file, newline='') as f:
        rows = list(csv.reader(f))
    if not rows:
        run.problem('%s.csv is empty' % name)
        return FILES[name], []
    header, rows = rows[0], rows[1:]
    if header != FILES[name]:
        gone = [c for c in FILES[name] if c not in header]
        run.problem('%s.csv has different columns than shared/gust_log.py%s'
                    % (name, ', missing: ' + ', '.join(gone) if gone else ''))
        if gone:
            return FILES[name], []
    whole = [row for row in rows if len(row) == len(header)]
    if len(whole) < len(rows):
        run.problem('%s.csv has %d damaged rows' % (name, len(rows) - len(whole)))
    return header, whole


def grouped_arrays(header, rows, keys, time, numbers):
    """Rows as arrays, one group per key, sorted by time."""
    places = [header.index(k) for k in keys]
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[p] for p in places)].append(row)
    result = {}
    for key, members in groups.items():
        table = np.array([[number(row[header.index(c)]) for c in [time] + numbers]
                          for row in members])
        table = table[np.isfinite(table[:, 0])]
        table = table[np.argsort(table[:, 0], kind='stable')]
        result[key] = dict(zip(['t_us'] + numbers, table.T))
    return result


def load_run(folder):
    run = Run(folder)
    try:
        with open(os.path.join(folder, 'settings_used.json')) as f:
            run.settings = json.load(f)
    except (OSError, ValueError):
        run.problem('settings_used.json is missing or damaged')
    for name in ('gusts', 'events', 'clocks'):
        header, rows = read_rows(run, name)
        setattr(run, name, [dict(zip(header, row)) for row in rows])
    header, rows = read_rows(run, 'samples')
    run.samples = grouped_arrays(header, rows, ['gust_number', 'drone'],
                                 'sender_time_shared_us', SAMPLE_NUMBERS)
    header, rows = read_rows(run, 'wind')
    run.wind = {key[0]: group for key, group in grouped_arrays(
        header, rows, ['gust_number'], 'sensor_time_shared_us',
        ['x_m', 'y_m', 'z_m', 'wind_m_s']).items()}
    return run


def condition_of(gust, settings):
    """Which condition a row of gusts.csv belongs to."""
    get = settings.get
    scout = get('positions.scout_from_flaps_m')
    main = get('positions.follower_from_flaps_main_m') - scout
    near = get('positions.follower_from_flaps_near_m') - scout
    spacing_m = number(gust['spacing_m'])
    spacing = ('main' if abs(spacing_m - main) < 0.01 else
               'near' if abs(spacing_m - near) < 0.01 else 'other')
    delay = number(gust['added_delay_ms'])
    return Condition(gust['controller'], gust['warning'],
                     int(delay) if np.isfinite(delay) else -1, gust['gust_type'], spacing)


def wanted_conditions(settings):
    """Every planned condition, in three groups, from Addendum 1 section 4."""
    controllers, warnings = ('pid', 'learning'), ('none', 'scout', 'reference')
    main = [Condition(c, w, 0, g, 'main') for c in controllers for w in warnings
            for g in settings.get('analysis.primary_gusts')]
    if settings.is_unknown('analysis.delay_sweep_gust'):
        return {'main': main, 'delay sweep': [], 'spacing test': []}
    gust = settings.get('analysis.delay_sweep_gust')
    delays = settings.get('warning.allowed_added_delays_ms')
    sweep = [Condition('learning', 'scout', d, gust, 'main') for d in delays if d > 0]
    sweep += [Condition('learning', 'reference', d, gust, 'main')
              for d in settings.get('gust_schedule.delay_sweep_reference_ms')]
    near = [Condition('learning', w, 0, gust, 'near') for w in warnings]
    return {'main': main, 'delay sweep': sweep, 'spacing test': near}


def wrong_condition(gust, settings):
    """Why this gust's labels can't be right, or '' if they are fine.

    The plan calls this a failed randomization. With one follower it means the
    wrong condition was run. This looks at labels only, never at a result.
    """
    test = gust['test']
    if test not in settings.names('tests'):
        return 'there is no test called %r' % test
    if gust['gust_type'] not in settings.names('gusts'):
        return 'there is no gust called %r' % gust['gust_type']
    for name in ('controller', 'warning'):
        if gust[name] != settings.get('tests.%s.%s' % (test, name)):
            return '%s means %s %s, but the log says %s' % (
                test, name, settings.get('tests.%s.%s' % (test, name)), gust[name])
    wanted = settings.get('gusts.%s.open_ms' % gust['gust_type'])
    if number(gust['gust_open_ms']) != wanted:
        return '%s should open the flaps for %s ms, not %s' % (
            gust['gust_type'], wanted, gust['gust_open_ms'])
    if gust['warning'] == 'none' and gust['warning_arrived_shared_us'] != '':
        return 'a gust with no warning got one'
    waited = (number(gust['warning_released_shared_us'])
              - number(gust['warning_arrived_shared_us'])) / 1000
    if abs(waited - number(gust['added_delay_ms'])) > DELAY_OFF_BY_MS:
        return 'the label says %s ms of added delay, but the warning waited %.0f ms' % (
            gust['added_delay_ms'], waited)
    return ''


def wrong_sender(run, gust):
    """Did the other kind of warning get sent? Says so, or gives ''."""
    senders = {e['sender'] for e in run.events
               if e['event'] == 'warning_sent' and e['gust_number'] == gust['gust_number']}
    if gust['warning'] == 'scout' and senders and 'scout' not in senders or (
            gust['warning'] == 'reference' and 'scout' in senders):
        return 'the label says a %s warning, but it came from the %s' % (
            gust['warning'], ' and the '.join(sorted(senders)))
    return ''


def check_run(run, settings, drones=('scout', 'follower')):
    """Look for missing values, dropped gusts and clock problems. Fills run.problems.

    drones: the ones that should be in this run. Phase 0 has one or none.
    """
    numbers = [int(n) for n in (number(g['gust_number']) for g in run.gusts) if np.isfinite(n)]
    for n, times in Counter(numbers).items():
        if times > 1:
            run.problem('gust number %d is used %d times' % (n, times), n)
    if numbers:
        for n in sorted(set(range(1, max(numbers) + 1)) - set(numbers)):
            run.problem('gust %d has no row in gusts.csv, so it was dropped' % n, n)
    for event in run.events:
        if event['event'] == 'rule_not_checked':
            run.problem('the flight program could not check a rule: ' + event['detail'],
                        event['gust_number'])
        if event['event'] == 'clock_problem':
            run.problem("the %s clock stopped being checked (%s). Don't trust the times after "
                        'that' % (event['sender'], event['detail']))
    rows = {g['gust_number'] for g in run.gusts}
    for event in run.events:
        if event['event'] == 'gust_started' and event['gust_number'] not in rows:
            run.problem('gust %s was started but has no row, so the program was probably killed'
                        % event['gust_number'], event['gust_number'])
    known = {g['gust_number'] for g in run.gusts}
    for key in sorted({key for key, _ in run.samples} - known):
        if run.gusts and key:
            run.problem('readings for gust %s, but no row in gusts.csv' % key, key)

    for gust in run.gusts:
        n = gust['gust_number']
        absent = [d for d in ('scout', 'follower') if d not in drones]
        empty = [c for c in GUST_MUST_HAVE if gust[c] == '' and not c.startswith(tuple(absent))]
        if empty:
            run.problem('empty boxes in gusts.csv: ' + ', '.join(empty), n)
        if gust['run_name'] != run.name:
            run.problem('gusts.csv says run %s' % gust['run_name'], n)
        opening = number(gust['flap_opening_ms'])
        if opening > settings.get('limits.max_flap_opening_ms'):
            run.problem('the flaps took %.0f ms to open, more than the plan allows' % opening, n)
        if gust['warning'] != 'none' and gust['warning_sent_shared_us'] == '':
            run.problem('a %s warning was due but never sent. It still counts, because a '
                        'warning that fails is part of the answer' % gust['warning'], n)
            if gust['warning'] == 'reference':
                run.problem('THE REFERENCE WARNING FAILED. Only broken equipment does that, so a '
                            'person has to look', n)
        told, sent = number(gust['flap_command_shared_us']), number(gust['warning_sent_shared_us'])
        if sent < told:
            run.problem('a false alarm: the warning was sent %.1f s before the flaps opened. The '
                        'real one may have been ignored' % ((told - sent) / 1e6), n)
        open_ms = (number(gust['flap_close_shared_us']) - told) / 1000
        if abs(open_ms - number(gust['gust_open_ms'])) > OPEN_OFF_BY_MS:
            run.problem('the flaps were told to close after %.0f ms, but the label %s means %s ms'
                        % (open_ms, gust['gust_type'], gust['gust_open_ms']), n)
        for drone in drones:
            if (n, drone) not in run.samples:
                run.problem('no readings from the %s' % drone, n)
                continue
            readings = run.samples[n, drone]
            trip = np.nanmedian(readings['arrival_time_shared_us'] - readings['t_us']) / 1000
            if not -settings.get('analysis.max_clock_uncertainty_ms') <= trip <= (
                    SLOWEST_READING_MS):
                run.problem('the %s readings seem to take %.0f ms to arrive, so its clock is '
                            'probably off' % (drone, trip), n)
        if n not in run.wind:
            run.problem('no wind readings', n)
    check_clocks(run, settings, drones)


def check_clocks(run, settings, drones):
    limit = settings.get('analysis.max_clock_uncertainty_ms')
    checks = defaultdict(list)
    for row in run.clocks:
        checks[row['device']].append({k: number(v) for k, v in row.items() if k != 'device'})
    if run.gusts:
        for device in ('arduino',) + tuple(drones):
            found = len(checks.get(device, []))
            if found < 2:
                run.problem('%s has %d clock checks. It needs at least 2' % (device, found))
    for device, rows in checks.items():
        worst = max(r['uncertainty_us'] for r in rows) / 1000
        if not worst <= limit:
            run.problem('the %s clock could be off by %.1f ms' % (device, worst))
    zeros = [number(g['flap_switch_shared_us']) for g in run.gusts]
    zeros = [z for z in zeros if np.isfinite(z)]
    if zeros != sorted(zeros):
        run.problem('time runs backward from one gust to the next')
    after = zeros[-1] if zeros else -np.inf
    for device, rows in checks.items():
        if max(r['shared_us'] for r in rows) < after:
            run.problem('no %s clock check after the last gust' % device)
    # Nothing can arrive before it was sent. Allow for how far off the clocks can be.
    slack = 2000 * limit
    for row in run.events:
        if not row['event'].startswith('warning_'):
            continue         # only messages travel. Other events just say when something happened
        early = number(row['sender_time_shared_us']) - number(row['arrival_time_shared_us'])
        if early > slack:
            run.problem('%s arrived %.0f ms before it was sent' % (row['event'], early / 1000),
                        row['gust_number'])


def frozen_part(run, group):
    """One group of a run's settings. Who approved the analysis isn't a setting to freeze."""
    part = run.settings.get(group)
    return {k: v for k, v in part.items() if k != 'approved_by'} if isinstance(part, dict) else part


def fingerprints(runs):
    """A code for every raw file. If one letter in a file changes, its code changes."""
    codes = {}
    for run in runs:
        for name in sorted(os.listdir(run.folder)):
            path = os.path.join(run.folder, name)
            if os.path.isfile(path):
                with open(path, 'rb') as f:
                    codes['%s/%s' % (run.name, name)] = hashlib.file_digest(f, 'sha256').hexdigest()
    return codes


def one_condition_flights(runs, settings):
    """Flights that flew only one condition. They can't be compared fairly."""
    flown = {}
    for run in runs:
        for gust in run.gusts:
            c = condition_of(gust, settings)._replace(gust='')
            flown.setdefault((run.name, gust['flight_number']), []).append(c)
    return [Problem(name, '', 'flight %s has only one condition. Every flight should mix them'
                    % flight) for (name, flight), found in flown.items()
            if len(found) > 1 and len(set(found)) == 1]


def changed_since(runs, settings):
    """Analysis choices that aren't the same now as when the gusts were flown.

    Picking a method or a limit after seeing the data is the one thing this folder has to
    prevent. A setting that is new since then doesn't count.
    """
    now, result = json.loads(json.dumps({g: settings.group(g) for g in FROZEN})), []
    for run in runs:
        different = []
        for group in FROZEN:
            different += different_names(frozen_part(run, group) or {}, now[group], group)
        choices = [d.removeprefix('analysis.') for d in different if d.startswith('analysis.')]
        others = [d for d in different if not d.startswith('analysis.')]
        if choices:
            result.append(Problem(run.name, '', 'analysis choices changed since this run: '
                                  + ', '.join(sorted(choices))))
        if others:
            result.append(Problem(run.name, '', 'settings changed since this run: '
                                  + ', '.join(sorted(others))))
    return result


def different_names(then, now, group):
    """Every setting with another value now. Outside [analysis], filling in an unknown is fine:
    a main test can't fly without the numbers it uses."""
    result = []
    for name, value in then.items():
        full, new = group + '.' + name, now.get(name) if isinstance(now, dict) else None
        if isinstance(value, dict):
            result += different_names(value, new, full)
        elif new != value and not (group != 'analysis' and isinstance(value, str)
                                   and value.startswith('unknown')):
            result.append(full)
    return result


def target_changed(runs, settings):
    """Addendum 1 allows a lower target, but only if it was chosen before those tests began."""
    now = settings.get('gusts_needed.per_condition')
    return [Problem(run.name, '', 'the target was %s valid gusts for each condition when this was '
                    'flown, and now it is %s. Addendum 1 only allows that before the tests begin. If '
                    'time ran out, keep the old target, use --early and report the final counts'
                    % (then, now)) for run in runs
            if (then := run.settings.get('gusts_needed', {}).get('per_condition', now)) != now]


def same_gusts(runs):
    """Pairs of runs with the same gusts in them, such as a copied folder with a new name."""
    seen, pairs = {}, []
    for run in runs:
        times = tuple(sorted((g['flap_command_shared_us'], g['flap_switch_shared_us'],
                              g['follower_battery_v']) for g in run.gusts))
        if times and times in seen:
            pairs.append((seen[times], run.name))
        seen.setdefault(times, run.name)
    return pairs


def run_choice(run, name):
    return run.settings.get('run', {}).get(name)


def worth_knowing(runs):
    """Differences that may be fine, but that a person should know about."""
    first = next((r for r in runs if r.settings), None)
    return [Problem(run.name, '', 'run.%s is %s here and %s in %s' % (
        name, run_choice(run, name), run_choice(first, name), first.name))
        for run in runs for name in WORTH_KNOWING
        if run.settings and run_choice(run, name) != run_choice(first, name)]


def changed_settings(runs):
    """Runs whose frozen settings differ from the first run's."""
    first = next((r for r in runs if r.settings), None)
    result = []
    for run in runs:
        different = [g for g in FROZEN if run.settings
                     and frozen_part(run, g) != frozen_part(first, g)]
        different += ['run.' + name for name in FROZEN_RUN if run.settings
                      and run_choice(run, name) != run_choice(first, name)]
        if different:
            result.append(Problem(run.name, '', 'settings changed since %s: %s'
                                  % (first.name, ', '.join(different))))
    return result
