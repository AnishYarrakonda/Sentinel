"""Answers from the three controller recordings, item 13 of the draft Phase 0 page.

    Phase0-steps    how long it takes from a new command to a new lean
    Phase0-brace    how far off the drone ends up with each warning lean
    Phase0-scout    how well the scout's wind estimate matches the wind sensor while it moves

Nothing here picks a setting. A person reads the tables and decides.
"""

import re
from collections import defaultdict

import numpy as np

from analysis.discard import in_seconds, longest_hole
from analysis.logs import number
from analysis.phase0 import half_rise, setup

LEAN = re.compile(r'([0-9.]+) degrees, starting')      # written by rig/session.py
STEP = re.compile(r'([+-][0-9.]+) m')                  # written by flight/steps.py
LUCK = 0.05


def typical(errors):
    """Root mean square: square, average, square root. Big misses count extra."""
    return float(np.sqrt(np.mean(np.square(errors)))) if len(errors) else np.nan


def middle(rows, name):
    """The average of one column, without the empty boxes."""
    values = [r[name] for r in rows if np.isfinite(r[name])]
    return float(np.mean(values)) if values else np.nan


# ---------- a. from command to lean ----------

def step_delays(runs, settings):
    """One row per 5 cm step. Each time is when half of the change was done, counted from the
    moment the new spot went to the radio. A step that can't be read has empty times and says why."""
    longest = settings.get('analysis.max_reading_gap_ms') / 1000 + 1e-3
    rows = []
    for run in runs:
        drone = next((d for (_, name), d in run.samples.items() if name == 'follower'), None)
        clock = [number(c['uncertainty_us']) / 1000 for c in run.clocks
                 if c['device'] == 'follower']
        steps = [(number(e['sender_time_shared_us']), float(STEP.match(e['detail'])[1]))
                 for e in run.events if e['event'] == 'step_sent']
        hold = run.settings.get('phase0_flight', {}).get(
            'step_hold_s', settings.get('phase0_flight.step_hold_s'))
        for n, (sent, step_m) in enumerate(steps, 1):
            row = {'run': run.name, 'step': n, 'step_cm': 100 * step_m,
                   'to_command_ms': np.nan, 'to_lean_ms': np.nan, 'command_to_lean_ms': np.nan,
                   'asked_deg': np.nan, 'leaned_deg': np.nan,
                   'clock_off_by_up_to_ms': max(clock, default=np.nan), 'why_not': ''}
            rows.append(row)
            if drone is None:
                row['why_not'] = 'no readings'
                continue
            inside, way = in_seconds(drone, sent), np.sign(step_m)
            # A jump toward the fans is a minus step, and it needs a lean toward the fans, also minus.
            asked, leaned = (half_rise(inside['t'], way * inside[name], 0.0, hold, settings)
                             for name in ('command_pitch_deg', 'pitch_deg'))
            if asked is None or leaned is None:
                row['why_not'] = 'no clear change in the %s' % (
                    'commanded lean' if asked is None else 'lean')
            elif longest_hole(inside['t'], 0.0, leaned[0]) > longest:
                row['why_not'] = 'readings are missing during the change'
            else:
                row |= {'to_command_ms': 1000 * asked[0], 'to_lean_ms': 1000 * leaned[0],
                        'command_to_lean_ms': 1000 * (leaned[0] - asked[0]),
                        'asked_deg': asked[1] - asked[2], 'leaned_deg': leaned[1] - leaned[2]}
    return rows


def steps_in_words(rows):
    if not rows:
        return []
    good = [r for r in rows if not r['why_not']]
    if not good:
        return ['- 5 cm steps: none of the %d steps could be read (%s)' % (
            len(rows), ', '.join(sorted({r['why_not'] for r in rows})))]
    times = np.array([r['to_lean_ms'] for r in good])
    return ['- 5 cm steps: half of the new lean is there %.0f ms after the new spot is sent, on '
            'average (%.0f to %.0f ms). %.0f ms of it is from the commanded lean to the real one. '
            '%d of %d steps could be read, and the clocks could be off by %.1f ms' % (
                times.mean(), times.min(), times.max(), middle(good, 'command_to_lean_ms'),
                len(good), len(rows), max(r['clock_off_by_up_to_ms'] for r in good))]


# ---------- b. how much to lean ----------

def chosen_lean(run, gust_number):
    """The warning lean of one gust in degrees, or None if the log doesn't say."""
    for event in run.events:
        if event['event'] == 'lean_chosen' and event['gust_number'] == gust_number:
            found = LEAN.match(event['detail'])
            return float(found[1]) if found else None
    return None


def came_too_late(run, gust_number):
    """True if the follower got no usable arrival time from the first message, so it never leaned."""
    first = next((e for e in run.events if e['event'] == 'warning_released'
                  and e['gust_number'] == gust_number), None)
    return first is None or first['detail'] != ''


def brace_leans(tried, settings):
    """tried: every brace gust, the valid ones measured. Returns (one row per lean, one row per
    flown setup).

    Only gusts with the same path, fans and starting time get compared.
    """
    groups = defaultdict(lambda: defaultdict(list))
    for r in tried:
        run, lean = r['_run'], chosen_lean(r['_run'], r['gust_number'])
        if lean is None:
            continue
        pattern, percent, path = setup(run)
        early = run.settings.get('warning_response', {}).get('start_early_ms', np.nan)
        wind = run.settings.get('gusts', {}).get('G-med', {}).get('reference_strength_m_s', np.nan)
        groups[path, pattern, percent, early, wind][lean].append(r)
    table, answers = [], []
    for (path, pattern, percent, early, wind), leans in sorted(groups.items()):
        same = {'path': path, 'fan_pattern': pattern, 'fan_percent': percent,
                'start_early_ms': early}
        valid = {lean: [g for g in gusts if g['state'] == 'valid']
                 for lean, gusts in leans.items()}
        valid = {lean: gusts for lean, gusts in valid.items() if gusts}
        none, mine = middle(valid.get(0.0, []), 'average_cm'), []
        for lean, gusts in sorted(valid.items()):
            errors = [g['average_cm'] for g in gusts]
            mine.append(same | {
                'warning_lean_deg': lean, 'lean_deg_per_m_s': lean / wind,
                'tried': len(leans[lean]), 'gusts': len(gusts),
                'average_cm': float(np.mean(errors)),
                'spread_cm': float(np.std(errors, ddof=1)) if len(errors) > 1 else np.nan,
                'peak_cm': middle(gusts, 'peak_cm'),
                'less_error_than_no_lean_percent': 100 * (1 - float(np.mean(errors)) / none),
                'most_lean_asked_deg': max(g['peak_tilt_deg'] for g in gusts),
                'warning_too_late': sum(came_too_late(g['_run'], g['gust_number'])
                                        for g in gusts) if lean else 0,
                'battery_v': middle(gusts, 'follower_battery_v')})
        table += mine
        some = [m for m in mine if m['warning_lean_deg'] > 0]
        if np.isfinite(none) and some:
            best = min(some, key=lambda m: m['average_cm'])
            answers.append(same | {
                'lowest_error_at_deg': best['warning_lean_deg'],
                'less_error_than_no_lean_percent': best['less_error_than_no_lean_percent'],
                'chance_it_is_luck': chance_of_luck(valid, settings),
                'largest_lean_flown': int(best is some[-1])})
        else:
            answers.append(same | {
                'lowest_error_at_deg': np.nan, 'less_error_than_no_lean_percent': np.nan,
                'chance_it_is_luck': np.nan, 'largest_lean_flown': 0})
    return table, answers


def chance_of_luck(leans, settings, times=2000):
    """If the lean made no difference, how often would the best lean still look this good?

    Mix up which gust had which lean, again and again. This allows for having picked the best of
    several leans, which makes a lucky winner likelier.
    """
    order = sorted(leans)
    errors = np.array([g['average_cm'] for lean in order for g in leans[lean]])
    which = np.repeat(np.arange(len(order)), [len(leans[lean]) for lean in order])

    def gain(values):
        averages = np.bincount(which, values) / np.bincount(which)
        return averages[0] - averages[1:].min()
    dice = np.random.default_rng(settings.get('analysis.random_seed'))
    seen = gain(errors) - 1e-9       # so rounding can't hide a tie
    as_good = sum(gain(dice.permutation(errors)) >= seen for _ in range(times))
    return (as_good + 1) / (times + 1)       # never 0: we only tried so many times


def brace_in_words(table, answers, tried):
    lines = []
    for a in answers:
        words = '- Warning lean on the %s at %g%%, starting %g ms early: ' % (
            a['path'], a['fan_percent'], a['start_early_ms'])
        mine = [m for m in table if all(m[k] == a[k] for k in (
            'path', 'fan_pattern', 'fan_percent', 'start_early_ms'))]
        if not np.isfinite(a['lowest_error_at_deg']):
            words += 'no comparison yet. It needs gusts with no lean and gusts with a lean'
        elif not a['less_error_than_no_lean_percent'] > 0:
            words += 'no lean had less error than 0 degrees'
        else:
            words += 'least error at %g degrees, %.0f%% less than with no lean. ' % (
                a['lowest_error_at_deg'], a['less_error_than_no_lean_percent'])
            luck = a['chance_it_is_luck']
            words += 'Luck alone would make some lean look this much better than none %s of the time%s' % (
                '%.0f%%' % (100 * luck) if luck >= 0.01 else 'less than 1%',
                ', so this is not clear yet' if luck > LUCK else '')
            if a['largest_lean_flown']:
                words += '. It is the largest lean flown, so the best one may be larger'
        lines.append(words)
        lines += ['  - %g degrees: %.2f cm in %d of %d gusts%s' % (
            m['warning_lean_deg'], m['average_cm'], m['gusts'], m['tried'],
            ', %d of them warned too late to lean' % m['warning_too_late']
            if m['warning_too_late'] else '') for m in mine]
    if tried:
        lines.append('  - %d of %d gusts counted. The leans were flown from small to large, never '
                     'shuffled, so a tired battery could look like an effect of the lean' % (
                         sum(m['gusts'] for m in table), tried))
    return lines


# ---------- c. the wind estimate on a moving scout ----------

def wind_at(wind, times, longest_s):
    """The sensor's wind at these moments. Empty where the sensor had no reading close by."""
    good = np.isfinite(wind['wind_m_s'])
    t, speed = wind['t'][good], wind['wind_m_s'][good]
    if len(t) < 2:
        return np.full(len(times), np.nan)
    after = np.clip(np.searchsorted(t, times), 1, len(t) - 1)
    near = (times >= t[0]) & (times <= t[-1]) & (t[after] - t[after - 1] <= longest_s)
    return np.where(near, np.interp(times, t, speed), np.nan)


def scout_wind(runs, settings):
    """One row per good gust: the scout's estimate against the wind sensor."""
    get, rows = settings.get, []
    longest = get('analysis.max_reading_gap_ms') / 1000 + 1e-3
    for run in runs:
        pattern, percent, path = setup(run)
        for gust in run.gusts:
            n, zero = gust['gust_number'], number(gust['flap_switch_shared_us'])
            if gust['valid'] != '1' or not np.isfinite(zero):
                continue
            row = {'run': run.name, 'gust_number': n, 'path': path, 'fan_pattern': pattern,
                   'fan_percent': percent, 'readings_with_estimate_percent': 0.0} | dict.fromkeys(
                ('error_m_s', 'always_guessing_the_average_m_s', 'reads_high_by_m_s',
                 'error_before_gust_m_s', 'estimate_later_by_ms', 'error_lined_up_m_s',
                 'peak_off_percent', 'scout_downwind_of_sensor_m'), np.nan) | {'why_not': ''}
            rows.append(row)
            if (n, 'scout') not in run.samples or n not in run.wind:
                row['why_not'] = 'no scout readings or no wind readings'
                continue
            scout, wind = in_seconds(run.samples[n, 'scout'], zero), in_seconds(run.wind[n], zero)
            told = (number(gust['flap_command_shared_us']) - zero) / 1e6
            t, guess = scout['t'], scout['wind_estimate_m_s']
            inside = (t >= -get('analysis.before_gust_s')) & (t <= get('analysis.window_s'))
            row['readings_with_estimate_percent'] = 100 * float(
                np.isfinite(guess[inside]).mean()) if inside.any() else 0.0
            if not np.isfinite(guess[inside]).any():
                row['why_not'] = 'the scout logged no wind estimate'
                continue
            truth = wind_at(wind, t, longest)
            both = inside & np.isfinite(guess) & np.isfinite(truth)
            if not both.any():
                row['why_not'] = 'the wind sensor has no readings at the same moments'
                continue
            off = guess - truth
            row |= {'error_m_s': typical(off[both]), 'reads_high_by_m_s': float(off[both].mean()),
                    'always_guessing_the_average_m_s': typical(truth[both] - truth[both].mean()),
                    'error_before_gust_m_s': typical(off[both & (t < told)])}
            # The gust reaches the scout and the sensor at different moments, because the scout
            # moves. Line both up, and what is left is the error of the estimate itself.
            end, known = get('analysis.window_s'), np.isfinite(guess)
            felt = half_rise(t[known], guess[known], told, end, settings)
            known = np.isfinite(wind['wind_m_s'])
            real = half_rise(wind['t'][known], wind['wind_m_s'][known], told, end, settings)
            if felt is None or real is None:
                row['why_not'] = 'the %s never felt the gust' % (
                    'sensor' if real is None else 'estimate')
                continue
            later = felt[0] - real[0]
            lined_up = guess - wind_at(wind, t - later, longest)
            place = scout['x_m'] - np.interp(t, wind['t'], wind['x_m'])
            row |= {'estimate_later_by_ms': 1000 * later,
                    'error_lined_up_m_s': typical(lined_up[inside & np.isfinite(lined_up)]),
                    'peak_off_percent': 100 * (felt[1] / real[1] - 1),
                    'scout_downwind_of_sensor_m': float(np.interp(felt[0], t, place))}
    return rows


def scout_in_words(rows, tried):
    lines = []
    for path, pattern, percent in sorted({(r['path'], r['fan_pattern'], r['fan_percent'])
                                          for r in rows}):
        mine = [r for r in rows if (r['path'], r['fan_pattern'], r['fan_percent'])
                == (path, pattern, percent)]
        measured = [r for r in mine if np.isfinite(r['error_m_s'])]
        start = '- Wind estimate while the scout flies the %s, fans %s at %g%%: ' % (
            path, pattern, percent)
        missed = defaultdict(int)
        for r in mine:
            missed[r['why_not']] += bool(r['why_not'])
        if measured:
            words = ('typically %.2f m/s off the sensor in %d gusts. Always guessing the average '
                     'would be %.2f m/s off. Before the gust it is %.2f m/s off' % (
                         middle(measured, 'error_m_s'), len(measured),
                         middle(measured, 'always_guessing_the_average_m_s'),
                         middle(measured, 'error_before_gust_m_s')))
            timed = [r for r in measured if not r['why_not']]
            if timed:
                later = [r['estimate_later_by_ms'] for r in timed]
                words += ('. It feels the gust %.0f to %.0f ms after the sensor (minus is before). '
                          'With that lined up, %.2f m/s off. Its peak is %+.0f%% off' % (
                              min(later), max(later), middle(timed, 'error_lined_up_m_s'),
                              middle(timed, 'peak_off_percent')))
        else:
            words = 'no answer'
        lines.append(start + words)
        lines += ['  - %d gusts: %s' % (times, why) for why, times in sorted(missed.items()) if why]
    if tried:
        lines.append('  - %d of %d gusts counted' % (len(rows), tried))
    return lines
