"""The log checker. Run it right after every session.

It says what is wrong with the logs and how many valid gusts each group has. It
does NOT show how well anything flew, so nobody is tempted to stop or change
something because of the results so far.

STOP  a person has to look at this before the next session
LOOK  worth a look, but the gusts can still count
"""

import csv
import json
import os

import numpy as np

from analysis.gust_table import one_gust, same_limits, write_csv
from analysis.load_logs import LogProblem, Run, find_runs, fingerprints, number
from analysis.results import group_name, key, planned_groups
from shared.gust_log import FILES
from shared.settings import SettingUnknown

MAY_BE_EMPTY = {'discard_reason', 'warning_sent_shared_us', 'warning_arrived_shared_us',
                'warning_released_shared_us', 'predicted_arrival_shared_us', 'detail', 'sender_time_us',
                'sender_time_shared_us', 'arrival_time_shared_us'}


class Findings(list):
    def add(self, level, run, text):
        self.append({'level': level, 'run': run, 'what': text})


def check_files(run, found):
    """Broken lines, and boxes that are empty but shouldn't be."""
    for name in FILES:
        with open(os.path.join(run.folder, name + '.csv'), newline='') as f:
            rows = csv.reader(f)
            header = next(rows, [])
            missing = [c for c in FILES[name] if c not in header]
            if missing:
                found.add('STOP', run.name, '%s.csv has no column %s' % (name, ', '.join(missing)))
            total, broken, empty = 0, 0, dict.fromkeys(header, 0)
            for row in rows:
                total += 1
                if len(row) != len(header):
                    broken += 1
                    continue
                for column, value in zip(header, row):
                    if value == '':
                        empty[column] += 1
        if broken:
            found.add('STOP', run.name, '%s.csv has %d broken lines' % (name, broken))
        if not total and name in ('gusts', 'samples', 'clocks'):
            found.add('LOOK', run.name, '%s.csv is empty' % name)
        never = [c for c, n in empty.items() if total and n == total and c not in MAY_BE_EMPTY]
        if never:
            found.add('LOOK', run.name, '%s.csv: always empty: %s' % (name, ', '.join(never)))
        for column, count in empty.items():
            if count and column not in MAY_BE_EMPTY and column not in never:
                found.add('LOOK', run.name, '%s.csv: %s is empty in %d of %d rows' % (
                    name, column, count, total))


def check_clocks(run, found):
    with open(os.path.join(run.folder, 'clocks.csv'), newline='') as f:
        rows = list(csv.DictReader(f))
    switches = [number(r['flap_switch_shared_us']) for r in run.rows]
    switches = [s for s in switches if s == s]
    most = run.settings.get('analysis.max_clock_uncertainty_ms')
    for device in sorted({r['device'] for r in rows} | {'arduino', 'scout', 'follower'}):
        times = [number(r['shared_us']) for r in rows if r['device'] == device]
        if not times:
            found.add('STOP', run.name, 'the clock of the %s was never checked' % device)
            continue
        if times != sorted(times):
            found.add('STOP', run.name, 'clock checks of the %s are out of order' % device)
        worst = max(number(r['uncertainty_us']) for r in rows if r['device'] == device) / 1000
        if not worst <= most:
            found.add('LOOK', run.name, 'the clock of the %s could be off by %.1f ms (limit %g)' % (
                device, worst, most))
        if switches and sum(t < min(switches) for t in times) < 2:
            found.add('LOOK', run.name, 'the clock of the %s was checked less than twice before '
                      'the first gust' % device)
        if switches and times[-1] < max(switches):
            found.add('LOOK', run.name, 'the clock of the %s was not checked after the last gust'
                      % device)


def check_gusts(run, found):
    get = run.settings.get
    seen = [int(number(r['gust_number'])) for r in run.rows]
    lost = sorted(set(range(1, max(seen, default=0) + 1)) - set(seen))
    if lost:
        found.add('STOP', run.name, 'gust %s has no row in gusts.csv' % ', '.join(map(str, lost)))
    if len(seen) != len(set(seen)):
        found.add('STOP', run.name, 'a gust number is used twice')
    logged = {int(number(g)) for g, _ in run.samples if number(g) >= 1}
    if logged - set(seen):
        found.add('STOP', run.name, 'samples.csv has gusts that gusts.csv does not: %s'
                  % sorted(logged - set(seen)))
    for r in run.rows:
        which = 'gust %s: ' % r['gust_number']
        opening = number(r['flap_opening_ms'])
        if opening > get('limits.max_flap_opening_ms'):
            found.add('LOOK', run.name, which + 'the flaps took %.0f ms to open' % opening)
        if not get('gust_schedule.wait_min_s') <= number(r['wait_s']) <= get('gust_schedule.wait_max_s'):
            found.add('LOOK', run.name, which + 'the random wait was %s s' % r['wait_s'])
        times = [number(r['warning_%s_shared_us' % w]) for w in ('sent', 'arrived', 'released')]
        # The clocks never match perfectly, so allow that much.
        slack = 1000 * get('analysis.max_clock_uncertainty_ms')
        if times[1] < times[0] - slack or times[2] < times[1] - slack:
            found.add('STOP', run.name, which + 'the warning times are in the wrong order')
        if r['warning'] != 'none' and not np.isfinite(times[0]):
            found.add('LOOK', run.name, which + 'no %s warning was sent. The gust still counts, '
                      'because a scout that misses a gust is part of the answer' % r['warning'])
        if np.isfinite(times[2]) and np.isfinite(times[1]):
            held = (times[2] - times[1]) / 1000 - number(r['added_delay_ms'])
            if abs(held) > 2 * get('analysis.max_clock_uncertainty_ms'):
                found.add('LOOK', run.name, which + 'the warning was held %.0f ms more than planned'
                          % held)


def check_mixing(rows, found):
    """Comparisons are only fair if the conditions are mixed inside each flight."""
    flights = {}
    for r in rows:
        flights.setdefault(r['flight'], []).append(r)
    for name, part in flights.items():
        if len(part) >= 6 and len({r['test'] for r in part}) == 1:
            found.add('STOP', name, 'all %d gusts of this flight are the same test. Then a flight '
                      'and a test can not be told apart' % len(part))
        elif len(part) >= 12 and len({r['controller'] for r in part}) == 1 \
                and part[0]['spacing_m'] > 1:
            found.add('LOOK', name, 'this flight has only one controller, so PID against learning '
                      'has to compare whole flights')
    seen = {}
    for r in rows:
        if r['valid']:
            place = (r['block_number'], key(r))
            seen[place] = seen.get(place, 0) + 1
    twice = {block for (block, _), n in seen.items() if n > 1}
    if twice:
        found.add('LOOK', 'all runs', 'some blocks have two valid gusts of one group: block %s'
                  % ', '.join(sorted(twice, key=number)))


def check_fingerprints(folder, out, found):
    """Remembers what every raw file looked like, and says if one changed since."""
    path = os.path.join(out, 'raw_fingerprints.json')
    now, before = fingerprints(folder), {}
    if os.path.exists(path):
        with open(path) as f:
            before = json.load(f)
    for name, code in before.items():
        if name not in now:
            found.add('STOP', name, 'this raw file is gone')
        elif now[name] != code:
            found.add('STOP', name, 'this raw file changed since the last check')
    with open(path, 'w') as f:
        json.dump(now | before, f, indent=1, sort_keys=True)    # keep the first code


def count_groups(rows, settings):
    target, plan = settings.get('gusts_needed.per_condition'), planned_groups(settings)
    out = []
    for group in list(plan) + sorted({key(r) for r in rows} - set(plan)):
        part = [r for r in rows if key(r) == group]
        valid = sum(r['valid'] for r in part)
        out.append({'group': group_name(group), 'for': plan.get(group, 'not in the plan'),
                    'tried': len(part), 'valid': valid,
                    'still_needed': max(0, target - valid) if group in plan else '',
                    'thrown_out_percent': 100 * (len(part) - valid) / len(part) if part else None,
                    'refly_whole_group': 'yes' if part and 1 - valid / len(part) > settings.get(
                        'analysis.max_discard_share') else ''})
    return out


def check(folder, out):
    """Check every run below a folder. Writes tables to `out` and returns the findings."""
    os.makedirs(out, exist_ok=True)
    if os.path.realpath(out).startswith(tuple(os.path.realpath(r) for r in find_runs(folder))):
        raise LogProblem('Write the results outside the raw log folders.')
    found, rows, used = Findings(), [], []
    check_fingerprints(folder, out, found)
    folders = find_runs(folder)
    if not folders:
        raise LogProblem('No run folders in %s. They look like 2027-01-02_T5_run01.' % folder)
    for place in folders:
        name = os.path.basename(place)
        try:
            run = Run(place)
        except (LogProblem, ValueError, OSError) as why:
            found.add('STOP', name, 'can not be read: %s' % why)
            continue
        try:
            check_files(run, found)
            check_clocks(run, found)
            check_gusts(run, found)
            if run.is_phase0:
                continue
            used.append((run.name, run.settings))
            same_limits([used[0], used[-1]])
            for row in run.rows:
                rows.append(one_gust(run, row, run.settings)[0])
        except SettingUnknown as why:
            found.add('STOP', name, 'the gusts could not be judged. %s' % why)
        except (LogProblem, KeyError, ValueError) as why:
            found.add('STOP', name, '%s: %s' % (type(why).__name__, why))
    for r in rows:
        if r['note']:
            found.add('STOP', r['run_name'], 'gust %s: %s' % (r['gust_number'], r['note']))
        if (r['logged_valid'] == '1') != bool(r['valid']):
            found.add('LOOK', r['run_name'], 'gust %s: the flight program says %s, the rules say %s' % (
                r['gust_number'], r['logged_reason'] or 'valid', r['reasons'] or 'valid'))
    if len({r['simulated'] for r in rows}) > 1:
        found.add('STOP', 'all runs', 'pretend and real gusts are in the same folder')
    check_mixing(rows, found)
    counts = count_groups(rows, used[0][1]) if used else []
    discards = [{k: r[k] for k in ('run_name', 'flight_number', 'gust_number', 'reasons', 'note')}
                for r in rows if not r['valid']]
    write_csv(os.path.join(out, 'problems.csv'), found or [{'level': '', 'run': '', 'what': 'none'}])
    write_csv(os.path.join(out, 'gusts_so_far.csv'), counts)
    write_csv(os.path.join(out, 'thrown_out.csv'), discards or [{'run_name': 'none'}])
    return found, counts, discards


def print_check(found, counts, discards):
    print('%d problems to STOP for, %d to LOOK at' % tuple(
        sum(f['level'] == level for f in found) for level in ('STOP', 'LOOK')))
    for f in sorted(found, key=lambda f: f['level'], reverse=True)[:40]:
        print('  %(level)s  %(run)s: %(what)s' % f)
    if len(found) > 40:
        print('  ... and %d more in problems.csv' % (len(found) - 40))
    print('%d gusts thrown out, listed in thrown_out.csv' % len(discards))
    for c in counts:
        print('  %-28s %4d valid of %4d tried  %s%s' % (
            c['group'], c['valid'], c['tried'],
            '%s to go' % c['still_needed'] if c['still_needed'] else '',
            '  REFLY THE WHOLE GROUP' if c['refly_whole_group'] else ''))
