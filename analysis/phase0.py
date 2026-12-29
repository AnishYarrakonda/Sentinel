"""Phase 0: what the fan wall does, and which wind, path and limits to use.

It suggests values. A person decides, puts them in shared/settings.toml and
freezes them. It tells the kinds of run apart by what is in them:

  wind.csv filled, no gusts, no drone        wind map
  gusts, no drone                            travel time
  drone, no gusts                            laps, in still air or steady wind
  gusts, drone hovering                      battery test
  gusts, drone on a path                     how much gusts vary on the path
"""

import os

import numpy as np

from analysis.bootstrap import smallest_effect_percent
from analysis.gust_table import write_csv
from analysis.load_logs import LogProblem, number, read_runs
from analysis.measures import cut, distance, horizontal, measure, time_average


def kind_of(run):
    gusts = [r for r in run.rows if np.isfinite(number(r['flap_switch_shared_us']))]
    drone = [part for (_, who), part in run.samples.items() if who == 'follower']
    if not drone:
        return 'travel' if gusts else 'map' if run.wind else 'empty'
    if not gusts:
        return 'laps'
    moved = max(np.ptp(part['command_%s_m' % a]) for part in drone for a in 'xyz')
    return 'spread' if moved > 0.01 else 'battery'


def wind_map(run):
    """Average wind at each place the sensor stood."""
    places = {}
    for part in run.wind.values():
        for x, y, z, wind in zip(part['x_m'], part['y_m'], part['z_m'], part['wind_m_s']):
            if np.isfinite(wind):
                places.setdefault((round(z, 2), round(y, 2), round(x, 2)), []).append(wind)
    return [{'run': run.name, 'fan_pattern': run.settings.get('run.fan_pattern'),
             'fan_percent': run.settings.get('run.fan_percent'), 'x_m': x, 'y_m': y, 'z_m': z,
             'from_flaps_m': x + run.settings.get('positions.scout_from_flaps_m'),
             'wind_m_s': np.mean(v), 'spread_m_s': np.std(v), 'readings': len(v)}
            for (z, y, x), v in sorted(places.items())]


def arrival(t, wind, before_s, share):
    """When the wind reaches half of its rise. Returns (seconds after the switch, peak).

    None if there is no clear gust: the rise has to stand out from the wobble before it.
    """
    calm = wind[(t >= -before_s) & (t < 0)]
    after = t >= 0
    if len(calm) < 2 or after.sum() < 2:
        return None
    level, peak = calm.mean(), wind[after].max()
    if peak - level < 5 * max(calm.std(), 1e-9):
        return None
    half = level + share * (peak - level)
    i = int(np.argmax(after & (wind >= half)))
    if i == 0 or wind[i] == wind[i - 1]:
        return float(t[i]), float(peak)
    return float(t[i - 1] + (t[i] - t[i - 1]) * (half - wind[i - 1]) / (wind[i] - wind[i - 1])), float(peak)


def travel_rows(run):
    get, out = run.settings.get, []
    for row in run.rows:
        wind = run.gust_data(row)['wind']
        if not wind or not np.isfinite(number(row['flap_switch_shared_us'])):
            continue
        good = np.isfinite(wind['wind_m_s'])
        found = arrival(wind['t'][good], wind['wind_m_s'][good], get('analysis.before_gust_s'),
                        get('analysis.arrival_rise_share'))
        out.append({'gust_type': row['gust_type'], 'z_m': round(float(wind['z_m'][0]), 2),
                    'from_flaps_m': round(float(wind['x_m'][0])
                                          + get('positions.scout_from_flaps_m'), 2),
                    'travel_ms': 1000 * found[0] if found else float('nan'),
                    'peak_m_s': found[1] if found else float('nan'),
                    'opening_ms': number(row['flap_opening_ms'])})
    return out


def travel_table(rows, settings):
    out, within = [], settings.get('analysis.repeat_within_share')
    for place in sorted({(r['gust_type'], r['z_m'], r['from_flaps_m']) for r in rows}):
        part = [r for r in rows if (r['gust_type'], r['z_m'], r['from_flaps_m']) == place]
        good = [r for r in part if np.isfinite(r['travel_ms'])]
        line = {'gust_type': place[0], 'z_m': place[1], 'from_flaps_m': place[2],
                'gusts': len(part), 'no_clear_gust': len(part) - len(good)}
        if good:
            travel, peak = (np.array([r[n] for r in good]) for n in ('travel_ms', 'peak_m_s'))
            off = np.abs(peak / peak.mean() - 1).max()
            line |= {'travel_ms': travel.mean(), 'travel_spread_ms': travel.std(ddof=1)
                     if len(travel) > 1 else float('nan'), 'peak_m_s': peak.mean(),
                     'furthest_peak_off_percent': 100 * off,
                     'peaks_repeat': 'yes' if off <= within and len(good) == len(part) else 'NO'}
        out.append(line)
    return out


def lap_time(part):
    """How long one lap takes, found from the commanded spots. None if they don't repeat."""
    t = part['t']
    step = 0.02
    grid = np.arange(t[0], t[-1], step)
    spots = np.column_stack([np.interp(grid, t, part['command_%s_m' % a]) for a in 'xyz'])
    size = np.ptp(spots, axis=0).max()
    if size < 0.01:
        return None
    apart = np.array([np.sqrt(((spots[k:] - spots[:-k]) ** 2).sum(axis=1).mean())
                      for k in range(1, max(2, int(len(grid) * 0.75)))])
    left = np.argmax(apart > 0.2 * size)          # first get clearly away from the start
    close = np.flatnonzero((apart < 0.05 * size) & (np.arange(len(apart)) > left))
    if not len(close) or not left:
        return None
    first = close[0]
    end = first
    while end + 1 < len(apart) and apart[end + 1] < apart[end]:
        end += 1
    return float((end + 1) * step)


def lap_rows(run):
    """Average and peak drift of every full lap."""
    get, out = run.settings.get, []
    for (_, who), part in sorted(run.samples.items()):
        if who != 'follower':
            continue
        part = part | {'t': (part['time_us'] - part['time_us'][0]) / 1e6}
        good = np.isfinite(horizontal(part))
        part = {n: v[good] for n, v in part.items()}
        if len(part['t']) < 10:
            continue
        lap = lap_time(part)
        if lap is None:
            raise LogProblem('%s: could not find a full lap in the commanded path' % run.name)
        lean = np.maximum(np.abs(part['command_roll_deg']), np.abs(part['command_pitch_deg']))
        safe = distance(part).max() <= get('limits.land_if_off_spot_m')
        if not run.settings.is_unknown('limits.max_tilt_deg'):
            safe = safe and np.nanmax(np.append(lean, 0)) < get('limits.max_tilt_deg') - 0.01
        for n in range(int((part['t'][-1] + 0.03) // lap)):
            piece = cut(part, n * lap, (n + 1) * lap)
            error = horizontal(piece)
            out.append({'run': run.name, 'path': get('run.path'),
                        'fan_pattern': get('run.fan_pattern'), 'fan_percent': get('run.fan_percent'),
                        'lap': n + 1, 'drift_cm': 100 * time_average(piece['t'], error),
                        'peak_cm': 100 * error.max(), 'safe': int(safe)})
    return out


def drift_table(rows, settings):
    """Added drift for each path, wind and fan pattern, and if it passes the three rules."""
    get, still, out = settings.get, {}, []

    def group(r):
        return r['path'], r['fan_pattern'] if r['fan_percent'] else 'still air', r['fan_percent']
    for place in sorted({group(r) for r in rows}, key=lambda g: (g[2] != 0,) + g):
        part = [r for r in rows if group(r) == place]
        drift = np.array([r['drift_cm'] for r in part])
        spread = drift.std(ddof=1) if len(drift) > 1 else float('nan')
        line = {'path': place[0], 'fan_pattern': place[1], 'fan_percent': place[2],
                'laps': len(part), 'drift_cm': drift.mean(), 'spread_cm': spread,
                'peak_cm': max(r['peak_cm'] for r in part),
                'safe': 'yes' if all(r['safe'] for r in part) else 'NO'}
        if not place[2]:
            still[place[0]] = (drift.mean(), spread)
        elif place[0] in still:
            calm, calm_spread = still[place[0]]
            added = drift.mean() - calm
            line |= {'added_drift_cm': added,
                     'large': 'yes' if added >= get('analysis.drift_large_times_spread')
                     * calm_spread else 'NO',
                     'consistent': 'yes' if spread <= get('analysis.drift_max_spread_share')
                     * drift.mean() else 'NO',
                     'spread_over_added': spread / added if added > 0 else float('nan')}
        out.append(line)
    return out


def test_wind(table):
    """The lowest wind where a path passes all three rules, and the most repeatable such path."""
    passed = [r for r in table if r['fan_pattern'] == 'all_on' and r.get('large') == 'yes'
              and r['consistent'] == 'yes' and r['safe'] == 'yes']
    if not passed:
        return None
    lowest = min(r['fan_percent'] for r in passed)
    return min((r for r in passed if r['fan_percent'] == lowest),
               key=lambda r: r['spread_over_added'])


def flown_gusts(run):
    out = []
    for row in run.rows:
        data = run.gust_data(row)
        if data['follower'] and np.isfinite(number(row['flap_switch_shared_us'])):
            found = measure(data['follower'], run.settings)
            if found:
                out.append(found | {'run': run.name, 'gust': row['gust_number'],
                                    'battery_v': number(row['follower_battery_v'])})
    return out


def battery_range(rows, settings):
    """The longest stretch of voltages where the peak error stays about the same.

    Returns (table, (low, high) or None).
    """
    step, same = (settings.get('analysis.battery_%s' % n) for n in ('step_v', 'same_within_share'))
    bins = {}
    for r in rows:
        bins.setdefault(round(r['battery_v'] / step), []).append(r['peak_cm'])
    names = sorted(bins)
    table = [{'battery_v': b * step, 'gusts': len(bins[b]), 'peak_cm': np.mean(bins[b])}
             for b in names]
    best = None
    for i in range(len(names)):
        for j in range(i, len(names)):
            if names[j] - names[i] != j - i:
                break                                 # a gap: nothing was measured in between
            means = np.array([line['peak_cm'] for line in table[i:j + 1]])
            if np.abs(means / means.mean() - 1).max() <= same and j > i and (
                    best is None or j - i > best[1] - best[0]):
                best = i, j
    if best is None:
        return table, None
    for n, line in enumerate(table):
        line['in_range'] = 'yes' if best[0] <= n <= best[1] else ''
    return table, ((names[best[0]] - 0.5) * step, (names[best[1]] + 0.5) * step)


def calm_wind(run):
    """Average wind in the last second before each medium gust, at the scout's sensor spot."""
    get, out = run.settings.get, []
    for row in run.rows:
        wind = run.gust_data(row)['wind']
        if not wind or row['gust_type'] != 'G-med' or abs(np.nanmean(wind['x_m'])) > 0.05:
            continue
        calm = cut(wind, -get('analysis.before_gust_s'), 0)['wind_m_s']
        calm = calm[np.isfinite(calm)]
        if len(calm):
            out.append(float(calm.mean()))
    return out


def analyze(folder, out):
    """Everything from Phase 0. Returns a dictionary for the report and the charts."""
    os.makedirs(out, exist_ok=True)
    maps, travel, laps, battery, spread, calm = [], [], [], [], [], []
    settings, simulated, used = None, False, []
    for run in read_runs(folder):
        if not run.is_phase0:
            continue
        settings = settings or run.settings
        kind = kind_of(run)
        used.append({'run': run.name, 'kind': kind})
        # Runs without gusts have no "simulated" column, but their names say SIM.
        simulated |= 'SIM' in run.name or any(r['simulated'] == '1' for r in run.rows)
        maps += wind_map(run) if kind == 'map' else []
        travel += travel_rows(run) if kind == 'travel' else []
        laps += lap_rows(run) if kind == 'laps' else []
        battery += flown_gusts(run) if kind == 'battery' else []
        spread += flown_gusts(run) if kind == 'spread' else []
        calm += calm_wind(run) if run.rows else []
    if not used:
        raise LogProblem('No Phase 0 runs in %s. Their names need Phase0 in them.' % folder)
    result = {'settings': settings, 'simulated': simulated, 'maps': maps, 'runs': used,
              'travel': travel_table(travel, settings), 'laps': laps,
              'drift': drift_table(laps, settings) if laps else [],
              'battery_gusts': battery, 'suggest': {}}
    suggest = result['suggest']
    chosen = test_wind(result['drift'])
    if chosen:
        suggest['run.fan_percent'], suggest['run.path'] = chosen['fan_percent'], chosen['path']
    result['battery'], volts = battery_range(battery, settings) if battery else ([], None)
    if volts:
        suggest['battery.min_usable_v'], suggest['battery.max_usable_v'] = volts
    if len(calm) > 1:
        suggest['limits.max_pre_gust_wind_m_s'] = float(np.mean(calm) + 3 * np.std(calm, ddof=1))
    if len(spread) > 1:
        target = settings.get('gusts_needed.per_condition')
        result['spread'] = []
        for name in ('average_cm', 'peak_cm'):
            values = np.array([r[name] for r in spread])
            share = values.std(ddof=1) / values.mean()
            pooled = target * len(settings.get('analysis.primary_gusts'))
            result['spread'].append({
                'measure': name, 'gusts': len(values), 'mean': values.mean(),
                'spread_percent': 100 * share, 'gusts_per_group': target,
                'smallest_effect_one_gust_type_percent':
                    smallest_effect_percent(share, target, settings),
                'smallest_effect_all_gust_types_percent':
                    smallest_effect_percent(share, pooled, settings),
                'same_with_3_questions_percent': smallest_effect_percent(share, pooled, settings, 3)})
    for name, table in (('wind_map', maps), ('travel_time', result['travel']), ('laps', laps),
                        ('drift', result['drift']), ('battery', result['battery']),
                        ('gust_spread', result.get('spread', [])), ('runs_used', used),
                        ('suggested_settings', [{'setting': k, 'value': v}
                                                for k, v in suggest.items()])):
        if table:
            write_csv(os.path.join(out, name + '.csv'), table)
    return result
