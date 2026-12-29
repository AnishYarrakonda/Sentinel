"""Turns raw logs into one row per gust: labels, measures, and if it counts.

Order matters. Each gust is judged without its labels, then measured. Only then
are the labels put next to the answer.
"""

import csv
import math

import numpy as np

from analysis.discard import blind, judge
from analysis.load_logs import LogProblem, number, read_runs
from analysis.measures import cut, horizontal, measure

LABELS = ['run_name', 'simulated', 'flight_number', 'gust_number', 'test', 'controller', 'warning',
          'warning_route', 'gust_type', 'path', 'block_number', 'scout_battery_id',
          'follower_battery_id']
# Limits that must stay the same for the whole experiment.
FROZEN = ['analysis.before_gust_s', 'analysis.window_s', 'limits.skip_if_tracking_lost_ms',
          'limits.skip_if_off_before_gust_m', 'limits.land_if_off_spot_m',
          'limits.max_tilt_deg', 'limits.max_pre_gust_wind_m_s', 'battery.min_usable_v',
          'battery.max_usable_v']
BAD_GUSTS = {'tilt_limit', 'stopped_early'}      # thrown out because the gust hit hard
GRID = np.arange(-1, 4.001, 0.05)


def wrong_condition(row, settings):
    """Did the log show something else than the test label says? Returns why, or None."""
    test = row['test']
    if test not in settings.names('tests'):
        return 'there is no test called %r' % test
    planned = settings.group('tests')[test]
    if (row['controller'], row['warning']) != (planned['controller'], planned['warning']):
        return '%s should be %s with %s warning, but the log says %s with %s' % (
            test, planned['controller'], planned['warning'], row['controller'], row['warning'])
    if planned['warning'] == 'none' and any(
            row['warning_%s_shared_us' % w] for w in ('sent', 'arrived', 'released')):
        return 'a warning was sent in a test without warnings'
    return None


def same_limits(runs_settings):
    """The limits every run used. Stops if they changed between runs."""
    first_name, first = runs_settings[0]
    for name, settings in runs_settings[1:]:
        for limit in FROZEN:
            if settings.get(limit) != first.get(limit):
                raise LogProblem('%s changed between %s (%s) and %s (%s). Limits have to stay '
                                 'frozen, so a person has to decide what to do.' % (
                                     limit, first_name, first.get(limit), name,
                                     settings.get(limit)))
    return first


def one_gust(run, row, settings):
    data = run.gust_data(row)
    reasons, stopped_at = judge(blind(row, data), settings)
    measured = kept = None
    if data['follower'] and 'flap_switch_missing' not in reasons:
        measured = measure(data['follower'], settings)
        if set(reasons) <= {'stopped_early'} and reasons and stopped_at is None:
            kept = None          # a person stopped it, so we don't know how it would have ended
        elif set(reasons) <= BAD_GUSTS:
            kept = measure(data['follower'], settings, stopped_at)
    why = wrong_condition(row, settings)
    if why:
        reasons, kept = list(dict.fromkeys(reasons + ['shuffle_failed'])), None
    out = {name: row[name] for name in LABELS}
    out |= {'flight': '%s/%s' % (row['run_name'], row['flight_number']),
            'added_delay_ms': int(number(row['added_delay_ms'])),
            'spacing_m': number(row['spacing_m']),
            'battery_v': number(row['follower_battery_v']),
            'valid': int(not reasons), 'reasons': ' '.join(reasons), 'note': why or '',
            'logged_valid': row['valid'], 'logged_reason': row['discard_reason'],
            'stopped_at_s': stopped_at,
            'bad_gust': int(bool(BAD_GUSTS & set(reasons)))}
    out |= measured or {}
    out |= {'kept_average_cm': kept['average_cm'], 'kept_peak_cm': kept['peak_cm']} if kept else {}
    curve = None
    if not reasons:
        part = cut(data['follower'], -1.05, 4.05)
        curve = np.interp(GRID, part['t'], 100 * horizontal(part))
    return out, curve


def build(folder):
    """All main-experiment gusts below a folder. Phase 0 runs are left out.

    Returns (rows, curves, settings). curves maps a row's place to its error over time.
    """
    rows, curves, used = [], {}, []
    for run in read_runs(folder):
        if run.is_phase0 or not run.rows:
            continue
        used.append((run.name, run.settings))
        same_limits([used[0], used[-1]])
        for row in run.rows:
            out, curve = one_gust(run, row, run.settings)
            if curve is not None:
                curves[len(rows)] = curve
            rows.append(out)
    if not rows:
        raise LogProblem('No main-experiment gusts in %s.' % folder)
    if len({row['simulated'] for row in rows}) != 1:
        raise LogProblem('Pretend and real gusts are in the same folder. Keep them apart.')
    return rows, curves, used[0][1]


def show(value):
    """How a value looks in a table."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ''
    if isinstance(value, float):
        return 'not in range' if math.isinf(value) else '%.4g' % value
    return value


def write_csv(path, rows):
    names = list(dict.fromkeys(name for row in rows for name in row))
    with open(path, 'w', newline='') as f:
        writer = csv.DictWriter(f, names, lineterminator='\n')
        writer.writeheader()
        writer.writerows({k: show(v) for k, v in row.items()} for row in rows)
