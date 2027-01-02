"""Phase 0 answers: wind maps, travel time, drift by fan pattern, battery range.

The kind of run comes from its name:
    Phase0-map      wind sensor only, flaps held open
    Phase0-travel   wind sensor only, gusts
    Phase0-path     one drone flying laps, no gusts
    Phase0-lean     one drone on the chosen path, the strongest gusts
    Phase0-battery  one drone hovering through gusts, from full to empty
    Phase0-spread   one drone on the chosen path, repeated G-med gusts

Three recordings are for the controller and the wind estimate. analysis/controller_recordings.py
works out their answers:
    Phase0-steps    one drone hovering in still air, its spot jumps 5 cm and back
    Phase0-brace    one drone on the chosen path, the warning lean raised in small steps
    Phase0-scout    the scout alone on its path, beside the wind sensor
"""

from collections import defaultdict

import numpy as np

from analysis.discard import in_seconds
from analysis.logs import number
from analysis.measures import CM, measure
from rig.wind_sensor import sensor_spot


def kind(run):
    """One of the names in DRONES below, such as 'map' or 'brace', or None for other runs."""
    label = run.name.split('_')[1].removeprefix('SIM-')
    return label.removeprefix('Phase0-') if label.startswith('Phase0-') else None


# The drones in each kind of run. Every other run has both.
DRONES = {'map': (), 'travel': (), 'path': ('follower',), 'battery': ('follower',),
          'lean': ('follower',), 'spread': ('follower',), 'steps': ('follower',),
          'brace': ('follower',), 'scout': ('scout',)}


def flap_distance(settings, x):
    return x + settings.get('positions.scout_from_flaps_m')


def setup(run):
    """Fan pattern, fan speed and path of a run. In still air the pattern is 'still air'."""
    used = run.settings.get('run', {})
    percent = used.get('fan_percent', 0)
    percent = percent if isinstance(percent, (int, float)) else np.nan
    return ('still air' if percent == 0 else used.get('fan_pattern', 'unknown'), percent,
            used.get('path', 'unknown'))


# ---------- wind maps ----------

def wind_maps(runs, settings):
    """Average wind at each spot, for each fan pattern and speed."""
    spots = defaultdict(list)
    for run in runs:
        pattern, percent, _ = setup(run)
        for wind in run.wind.values():
            for x, y, z, speed in zip(wind['x_m'], wind['y_m'], wind['z_m'], wind['wind_m_s']):
                if np.isfinite(speed):
                    spots[pattern, percent, round(x, 2), round(y, 2), round(z, 2)].append(speed)
    return [{'fan_pattern': p, 'fan_percent': f, 'from_flaps_m': round(flap_distance(settings, x), 2),
             'y_m': y, 'z_m': z, 'wind_m_s': float(np.mean(s)), 'spread_m_s': float(np.std(s)),
             'readings': len(s)} for (p, f, x, y, z), s in sorted(spots.items())]


# ---------- travel time ----------

def half_rise(t, values, start, end, settings):
    """(when half of the rise was done, the peak, the level before). None without a clear rise.

    Before: the last second before start. The peak is looked for from start to end."""
    get = settings.get
    good = np.isfinite(values)
    t, values = t[good], values[good]
    calm = values[(t >= start - get('analysis.before_gust_s')) & (t < start)]
    after = (t >= start) & (t <= end)
    if not len(calm) or after.sum() < 3:
        return None
    # Smooth over a short time, or one noisy reading would pass for the peak.
    width = max(1, round(get('analysis.wind_smoothing_ms') / 1000 / np.median(np.diff(t))))
    smooth = np.convolve(values, np.ones(width) / width, mode='same')
    peak_at = np.flatnonzero(after)[np.argmax(smooth[after])]
    level = calm.mean() + get('analysis.arrival_rise_share') * (smooth[peak_at] - calm.mean())
    # Go back from the peak to the last moment the value was still under that level.
    under = np.flatnonzero(smooth[:peak_at] < level)
    if not len(under) or smooth[peak_at] <= calm.mean() + 3 * calm.std():
        return None
    i = under[-1]
    part = (level - smooth[i]) / (smooth[i + 1] - smooth[i])
    return float(t[i] + part * (t[i + 1] - t[i])), float(smooth[peak_at]), float(calm.mean())


def arrival(wind, flaps_told_s, settings):
    """(when the gust arrived, its peak). Arrived: half way from calm to peak."""
    found = half_rise(wind['t'], wind['wind_m_s'], flaps_told_s,
                      settings.get('analysis.window_s'), settings)
    return found and found[:2]


def travel_times(runs, settings):
    """One row per sensor spot, gust type and fan speed. Faster wind arrives sooner."""
    spots, missed = defaultdict(list), defaultdict(int)
    for run in runs:
        for gust in run.gusts:
            wind = run.wind.get(gust['gust_number'])
            zero = number(gust['flap_switch_shared_us'])
            if wind is None or not np.isfinite(zero):
                continue
            spot = (gust['gust_type'], setup(run)[1],
                    round(flap_distance(settings, float(np.nanmedian(wind['x_m']))), 2),
                    round(float(np.nanmedian(wind['y_m'])), 2),
                    round(float(np.nanmedian(wind['z_m'])), 2))
            told = (number(gust['flap_command_shared_us']) - zero) / 1e6
            found = arrival(in_seconds(wind, zero), told, settings)
            if found is None:
                missed[spot] += 1
            else:
                spots[spot].append(found)
    allowed, rows = settings.get('analysis.repeat_within_share'), []
    for (gust, percent, distance, y, z), found in sorted(spots.items()):
        times, peaks = np.array(found).T
        off = abs(peaks / peaks.mean() - 1)
        rows.append({'gust_type': gust, 'fan_percent': percent, 'from_flaps_m': distance, 'y_m': y, 'z_m': z,
                     'gusts': len(times),
                     'travel_ms': 1000 * times.mean(),
                     'travel_spread_ms': 1000 * times.std(ddof=1) if len(times) > 1 else np.nan,
                     'peak_m_s': peaks.mean(), 'worst_peak_off_percent': 100 * off.max(),
                     'peaks_repeat': int(off.max() <= allowed),
                     'gusts_never_felt': missed[gust, percent, distance, y, z]})
    # A spot where no gust was ever felt still has to show up, or nobody would notice.
    for (gust, percent, distance, y, z), times in sorted(missed.items()):
        if (gust, percent, distance, y, z) not in spots:
            rows.append(dict.fromkeys(('travel_ms', 'travel_spread_ms', 'peak_m_s',
                                       'worst_peak_off_percent'), np.nan)
                        | {'gust_type': gust, 'fan_percent': percent, 'from_flaps_m': distance, 'y_m': y, 'z_m': z,
                           'gusts': 0, 'peaks_repeat': 0, 'gusts_never_felt': times})
    return rows


# ---------- drift on a path ----------

def laps(drone):
    """(average error, largest error) of each full lap, in cm. A lap ends where the command first started."""
    t = drone['t']
    spot = np.stack([drone['command_%s_m' % a] for a in 'xyz'], axis=1)
    good = np.isfinite(spot).all(axis=1) & np.isfinite(drone['x_m'])
    t, spot = t[good], spot[good]
    off = np.hypot(drone['x_m'][good] - spot[:, 0], drone['y_m'][good] - spot[:, 1])
    if len(t) < 10:
        return []
    speed = np.gradient(spot, t, axis=0)
    from_start = np.linalg.norm(spot - spot[0], axis=1)
    near = 2 * np.max(np.linalg.norm(np.diff(spot, axis=0), axis=1))   # two steps
    same_way = speed @ speed[0] > 0
    ends, away = [0], False
    for i in range(1, len(t)):
        if from_start[i] > 3 * near:
            away = True
        elif away and same_way[i] and from_start[i] <= near:
            closest = i + int(np.argmin(from_start[i:i + 5]))
            ends.append(closest)
            away = False
    return [(CM * float(np.mean(off[a:b])), CM * float(np.max(off[a:b])))
            for a, b in zip(ends, ends[1:])]


AFTER_LAST_LAP_US = 200_000     # a lap is only seen to end once the next one has begun


def on_path(run, drone_name):
    """The readings between path_start and path_end, so takeoff and landing don't count.

    In wind, only the laps the flight program counted: before that the fans were speeding up."""
    parts = [group for (_, name), group in run.samples.items() if name == drone_name]
    if not parts:
        return []
    whole = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    order = np.argsort(whole['t_us'], kind='stable')
    whole = {k: v[order] for k, v in whole.items()}
    counted = any(e['event'] == 'counted_laps_start' for e in run.events)
    names = ('counted_laps_start', 'counted_laps_end') if counted else ('path_start', 'path_end')
    if not counted and not run.simulated:
        run.problem('no counted_laps_start event, so laps that are not like the others may be in '
                    'here')
    marks = {name: [] for name in names}
    for event in run.events:
        if event['event'] in marks and event['sender'] == drone_name:
            marks[event['event']].append(number(event['sender_time_shared_us']))
    starts, stops = marks.values()
    if not starts:
        run.problem('no path_start event, so takeoff and landing may be counted as drift')
        return [in_seconds(whole, whole['t_us'][0])]
    result = []
    for i, start in enumerate(starts):
        end = stops[i] if i < len(stops) else np.inf
        end += AFTER_LAST_LAP_US if counted else 0
        inside = (whole['t_us'] >= start) & (whole['t_us'] <= end)
        if inside.any():
            result.append(in_seconds({k: v[inside] for k, v in whole.items()}, start))
    return result


def drift(runs, settings):
    """Drift for each path, fan pattern and speed, against the draft page's three limits."""
    get, unsafe = settings.get, defaultdict(bool)
    groups, peaks = defaultdict(list), defaultdict(list)
    for run in runs:
        pattern, percent, path = setup(run)
        key = (path, pattern, percent)
        for drone in on_path(run, 'follower'):
            found = laps(drone)
            if not found:
                run.problem('no full lap found, so this run says nothing about drift')
            groups[key] += [average for average, _ in found]
            peaks[key] += [peak for _, peak in found]
            lean = np.fmax(abs(drone['command_roll_deg']), abs(drone['command_pitch_deg']))
            off = np.hypot(drone['x_m'] - drone['command_x_m'], drone['y_m'] - drone['command_y_m'])
            unsafe[key] |= bool(np.nanmax(lean, initial=0) >= get('limits.max_tilt_deg')
                                or np.nanmax(off, initial=0) > get('limits.land_if_off_spot_m'))
        unsafe[key] |= any(e['event'] == 'stopped_early' for e in run.events)
    still = {path: values for (path, pattern, _), values in groups.items()
             if pattern == 'still air' and len(values) > 1}
    rows = []
    for (path, pattern, percent), values in sorted(groups.items()):
        if len(values) < 2:
            continue
        mean, spread = np.mean(values), np.std(values, ddof=1)
        row = {'path': path, 'fan_pattern': pattern, 'fan_percent': percent, 'laps': len(values),
               'drift_cm': mean, 'peak_drift_cm': np.mean(peaks[path, pattern, percent]),
               'lap_spread_cm': spread, 'added_drift_cm': np.nan,
               'large': '', 'consistent': '', 'safe': int(not unsafe[path, pattern, percent]),
               'spread_over_added': np.nan}
        if path in still and pattern != 'still air':
            added = mean - np.mean(still[path])
            row |= {'added_drift_cm': added,
                    'large': int(added >= max(get('analysis.drift_large_times_spread')
                                              * np.std(still[path], ddof=1),
                                              CM * get('analysis.drift_at_least_m'))),
                    'consistent': int(spread <= get('analysis.drift_max_spread_share') * mean),
                    'spread_over_added': spread / added if added > 0 else np.nan}
        rows.append(row)
    return rows


def wind_at_scout(maps, percent, settings):
    """Average wind at the scout spot with every fan at this speed, or None."""
    spot = [settings.get('positions.scout_' + name)
            for name in ('from_flaps_m', 'y_m', 'height_m')]
    found = [r['wind_m_s'] for r in maps
             if (r['fan_pattern'], r['fan_percent']) == ('all_on', percent)
             and np.allclose([r['from_flaps_m'], r['y_m'], r['z_m']], spot, atol=0.02)]
    return float(np.mean(found)) if found else None


def test_wind(rows, maps, settings):
    """(the best path at the test wind, or None, and notes on the speeds that were left out).

    The test wind is the slowest speed with every fan on that gives enough wind at the scout spot
    and where a path passes all three limits. Paths the main tests don't use can't be picked."""
    allowed = settings.get('paths.main_test_paths')
    wanted, notes = settings.get('wind.scout_spot_at_least_m_s'), []
    passed = [r for r in rows if r['fan_pattern'] == 'all_on'
              and r['large'] == r['consistent'] == r['safe'] == 1]
    for percent in sorted({r['fan_percent'] for r in passed}):
        here = [r for r in passed if r['fan_percent'] == percent]
        usable = [r for r in here if r['path'] in allowed]
        if not usable:
            notes.append("Fans at %g%%: only the %s passed, and the main tests don't use it" % (
                percent, ' and the '.join(sorted(r['path'] for r in here))))
            continue
        wind = wind_at_scout(maps, percent, settings)
        if wind is None:       # a faster speed can't be called the slowest until this is known
            return None, notes + ['Fans at %g%%: a path passed, but the wind at the scout spot '
                                  "wasn't measured at this speed. Measure it first" % percent]
        if wind >= wanted:
            return min(usable, key=lambda r: r['spread_over_added']), notes
        notes.append('Fans at %g%%: a path passed, but the scout spot only gets %.2f m/s, and '
                     'it needs %g' % (percent, wind, wanted))
    return None, notes


# ---------- battery ----------

def battery_gusts(runs, settings):
    rows = []
    for run in runs:
        for gust in run.gusts:
            drone = run.samples.get((gust['gust_number'], 'follower'))
            zero = number(gust['flap_switch_shared_us'])
            if drone is None or not np.isfinite(zero):
                continue
            inside = in_seconds(drone, zero)
            window = (inside['t'] >= 0) & (inside['t'] <= settings.get('analysis.window_s'))
            motors = np.array([inside['motor%d' % i][window] for i in range(1, 5)])
            found = measure(inside, settings)
            rows.append({'run': run.name, 'gust_number': gust['gust_number'],
                         'battery_id': gust['follower_battery_id'],
                         'battery_v': number(gust['follower_battery_v']),
                         'peak_cm': found['peak_cm'], 'average_cm': found['average_cm'],
                         'peak_tilt_deg': found['peak_tilt_deg'],
                         'highest_motor': float(np.nanmax(motors))})
    return [r for r in rows if np.isfinite(r['battery_v'])]


def fit_bend(volts, values, bends):
    """Fit 'flat, then a straight line below the bend'. Returns (bend, leftover error)."""
    best = (np.nan, np.inf)
    for bend in bends:
        below = np.maximum(0, bend - volts)
        table = np.stack([np.ones_like(volts), below], axis=1)
        answer = np.linalg.lstsq(table, values, rcond=None)[0]
        leftover = float(((values - table @ answer) ** 2).sum())
        if leftover < best[1]:
            best = (float(bend), leftover)
    return best


def battery_range(rows, settings, times=500):
    """The voltage range where the drone behaves the same.

    Fits a line that is flat and then bends. Below the bend the drone gets worse
    or better. To be careful we use the upper end of the bend's error bar.
    """
    if len(rows) < 10:
        return None
    volts = np.array([r['battery_v'] for r in rows])
    peaks = np.array([r['peak_cm'] for r in rows])
    bends = np.linspace(*np.percentile(volts, [10, 90]), 41)
    bend, leftover = fit_bend(volts, peaks, bends)
    flat = float(((peaks - peaks.mean()) ** 2).sum())
    dice = np.random.default_rng(settings.get('analysis.random_seed'))
    # Could a flat line look this bent by luck? Shuffle the voltages and see.
    gain = 1 - leftover / flat
    by_luck = np.mean([1 - fit_bend(dice.permutation(volts), peaks, bends)[1] / flat >= gain
                       for _ in range(times)])
    result = {'tested_from_v': float(volts.min()), 'tested_to_v': float(volts.max()),
              'gusts': len(rows), 'chance_bend_is_luck': float(by_luck)}
    top = float(np.floor(100 * volts.max()) / 100)
    if by_luck > 0.05:
        return result | {'min_usable_v': float(np.ceil(100 * volts.min()) / 100),
                         'max_usable_v': top,
                         'bend_v': np.nan, 'note': 'no clear change over the tested range'}
    redrawn = []
    for _ in range(times):
        pick = dice.integers(0, len(rows), len(rows))
        redrawn.append(fit_bend(volts[pick], peaks[pick], bends)[0])
    return result | {'min_usable_v': float(np.ceil(100 * np.percentile(redrawn, 97.5)) / 100),
                     'max_usable_v': top, 'bend_v': bend, 'note': ''}


# ---------- how much gusts vary ----------

def gust_spread(gusts, settings):
    """How much the error changes from gust to gust, and what 80 gusts can then detect."""
    values = np.array([g['average_cm'] for g in gusts])
    if len(values) < 5:
        return []
    share = values.std(ddof=1) / values.mean()
    n = settings.get('gusts_needed.per_condition')
    types = len(settings.get('analysis.primary_gusts'))
    # 2.8 = 1.96 + 0.84: a 5% false alarm rate and an 80% chance to catch a real effect.
    return [{'gusts': len(values), 'average_cm': values.mean(), 'spread_percent': 100 * share,
             'smallest_benefit_seen_one_gust_type_percent': 100 * 2.8 * share * np.sqrt(2 / n),
             'smallest_benefit_seen_all_gust_types_percent':
                 100 * 2.8 * share * np.sqrt(2 / (n * types))}]


def leans(runs, settings):
    """The most lean the controller asked for, for each gust type and fan speed."""
    most, count = defaultdict(float), defaultdict(int)
    for run in runs:
        for gust in run.gusts:
            drone = run.samples.get((gust['gust_number'], 'follower'))
            if drone is None or not np.isfinite(number(gust['flap_switch_shared_us'])):
                continue
            key = gust['gust_type'], setup(run)[1]
            lean = np.fmax(abs(drone['command_roll_deg']), abs(drone['command_pitch_deg']))
            most[key] = max(most[key], float(np.nanmax(lean, initial=0)))
            count[key] += 1
    limit = settings.get('phase0_flight.lean_ok_deg')
    return [{'gust_type': kind, 'fan_percent': percent, 'gusts': count[kind, percent],
             'most_lean_deg': lean, 'use_a_lower_fan_speed': int(lean > limit)}
            for (kind, percent), lean in sorted(most.items())]


def at_main_test_spot(wind, settings):
    """Was the wind sensor where it stands in the main tests? The plan's limit for the wind
    before a gust (section 25) is for that one spot."""
    here = [float(np.nanmedian(wind[a + '_m'])) for a in 'xyz']
    return bool(np.allclose(here, sensor_spot(settings), atol=0.05))


def front_speed_shares(travel, settings):
    """For each gust type: how fast its front really moves from the scout spot to the follower
    spot, as a share of the wind at the scout spot. The follower needs it to know when to lean."""
    get = settings.get

    def at(gust, distance, side, height):
        for r in travel:
            if r['gust_type'] == gust and r['gusts'] and abs(r['from_flaps_m'] - distance) < 0.02 \
                    and abs(r['y_m'] - side) < 0.02 and abs(r['z_m'] - height) < 0.02:
                return r
    shares = {}
    for gust in sorted({r['gust_type'] for r in travel}):
        first = at(gust, get('positions.scout_from_flaps_m'), get('positions.scout_y_m'),
                   get('positions.scout_height_m'))
        then = at(gust, get('positions.follower_from_flaps_main_m'), get('positions.follower_y_m'),
                  get('positions.follower_height_m'))
        if first and then and then['travel_ms'] > first['travel_ms']:
            speed = 1000 * (then['from_flaps_m'] - first['from_flaps_m']) / (
                then['travel_ms'] - first['travel_ms'])
            shares[gust] = float(speed / first['peak_m_s'])
    return shares


def suggested_settings(travel, battery, calm_winds, settings, fan_percent=None):
    """Numbers a person can copy into shared/settings.toml after checking them.

    fan_percent: the test wind. If gusts were recorded at several speeds, only that one counts."""
    rows = []
    if len({r['fan_percent'] for r in travel}) > 1:
        travel = [r for r in travel if r['fan_percent'] == fan_percent]

    def suggest(name, value, why):
        rows.append({'setting': name, 'value': value, 'where_it_comes_from': why})
    height = settings.get('positions.follower_height_m')
    side = settings.get('positions.follower_y_m')
    for spot in ('main', 'near'):
        distance = settings.get('positions.follower_from_flaps_%s_m' % spot)
        for r in travel:
            if abs(r['from_flaps_m'] - distance) < 0.02 and abs(r['z_m'] - height) < 0.02 \
                    and abs(r['y_m'] - side) < 0.02 and r['gusts']:
                suggest('gusts.%s.travel_time_%s_ms' % (r['gust_type'], spot),
                        round(r['travel_ms']), 'average of %d gusts' % r['gusts'])
                if spot == 'main':
                    suggest('gusts.%s.reference_strength_m_s' % r['gust_type'],
                            round(r['peak_m_s'], 2), 'average peak')
    shares = front_speed_shares(travel, settings)
    if shares:
        suggest('warning.front_speed_share', round(float(np.mean(list(shares.values()))), 2),
                'average of ' + ', '.join('%s %.2f' % one for one in sorted(shares.items())))
    if battery:
        why = battery['note'] or 'the drone changes below %.2f V' % battery['bend_v']
        suggest('battery.min_usable_v', battery['min_usable_v'], why)
        suggest('battery.max_usable_v', battery['max_usable_v'], 'highest voltage tested')
    if len(calm_winds) > 2:
        suggest('limits.max_pre_gust_wind_m_s',
                round(float(np.mean(calm_winds) + 3 * np.std(calm_winds, ddof=1)), 3),
                'average before %d gusts, plus 3 standard deviations' % len(calm_winds))
    return rows
