"""The questions, and the math that answers each one.

A group is (test, gust type, added delay, spacing). Each question is a small
function of the group averages, so the same function gives the answer and its
error bars (see bootstrap.py).

What is approved and what is only suggested is marked in every table:
  approved   from the approved plan or Addendum 1. This is the main result
  proposed   Claude's suggestion, shown beside it. A person has to approve it
"""

import math

import numpy as np

from analysis.bootstrap import (Groups, holm, interval, p_value, share_interval,
                                smallest_effect_percent)

PID, LEARNING = ('T1', 'T2', 'T3'), ('T4', 'T5', 'T6')      # no warning, scout, reference
REFERENCE_DELAYS_MS = (300, 600)      # plan, Addendum 1 section 4
NAMES = {'T1': 'PID, no warning', 'T2': 'PID, scout warning', 'T3': 'PID, reference warning',
         'T4': 'Learning, no warning', 'T5': 'Learning, scout warning',
         'T6': 'Learning, reference warning'}


def key(row):
    return row['test'], row['gust_type'], row['added_delay_ms'], round(row['spacing_m'], 3)


def group_name(group):
    test, gust, delay, spacing = group
    return '%s %s %d ms %.2f m' % (test, gust, delay, spacing)


def main_spacing(settings):
    get = settings.get
    return round(get('positions.follower_from_flaps_main_m') - get('positions.scout_from_flaps_m'), 3)


def near_spacing(settings):
    get = settings.get
    return round(get('positions.follower_from_flaps_near_m') - get('positions.scout_from_flaps_m'), 3)


def planned_groups(settings):
    """Every group in Addendum 1, section 4, and which comparison it is for."""
    gusts, main, near = settings.get('analysis.primary_gusts'), main_spacing(settings), near_spacing(settings)
    plan = {(t, g, 0, main): 'main' for t in PID + LEARNING for g in gusts}
    if not settings.is_unknown('analysis.delay_sweep_gust'):
        gust = settings.get('analysis.delay_sweep_gust')
        delays = [d for d in settings.get('warning.allowed_added_delays_ms') if d]
        plan |= {('T5', gust, d, main): 'delay sweep' for d in delays}
        plan |= {('T6', gust, d, main): 'delay sweep' for d in REFERENCE_DELAYS_MS}
        plan |= {(t, gust, 0, near): 'spacing' for t in LEARNING}
    return plan


# ---------- the questions ----------

class Question:
    def __init__(self, name, work_out, unit, expect='', status='approved', groups=(), family=''):
        self.name, self.work_out, self.unit = name, work_out, unit
        self.expect, self.status, self.groups, self.family = expect, status, list(groups), family


def questions(settings):
    gusts, s = settings.get('analysis.primary_gusts'), main_spacing(settings)

    def pooled(m, test):
        """Average of the gust-type averages, so each gust type has equal weight."""
        return sum(m[test, g, 0, s] for g in gusts) / len(gusts)

    def percent(m, base, tested, only=gusts):
        """Percent improvement in each gust type first, then their average."""
        return sum(100 * (m[base, g, 0, s] - m[tested, g, 0, s]) / m[base, g, 0, s]
                   for g in only) / len(only)

    def cells(*tests, only=gusts):
        return [(t, g, 0, s) for t in tests for g in only]

    out = []

    def ask(*args, **more):
        out.append(Question(*args, **more))

    ask('Learning controller minus PID, both without a warning',
        lambda m: pooled(m, 'T4') - pooled(m, 'T1'), 'cm', 'below', groups=cells('T1', 'T4'),
        family='main')
    ask('PID: scout warning minus no warning',
        lambda m: pooled(m, 'T2') - pooled(m, 'T1'), 'cm', 'below', groups=cells('T1', 'T2'),
        family='main')
    ask('Learning: scout warning minus no warning',
        lambda m: pooled(m, 'T5') - pooled(m, 'T4'), 'cm', 'below', groups=cells('T4', 'T5'),
        family='main')
    ask('PID: reference warning minus no warning',
        lambda m: pooled(m, 'T3') - pooled(m, 'T1'), 'cm', groups=cells('T1', 'T3'))
    ask('Learning: reference warning minus no warning',
        lambda m: pooled(m, 'T6') - pooled(m, 'T4'), 'cm', groups=cells('T4', 'T6'))
    ask('Learning controller: improvement over PID, no warning',
        lambda m: percent(m, 'T1', 'T4'), '%', groups=cells('T1', 'T4'))
    for name, (none, scout, reference) in (('PID', PID), ('Learning', LEARNING)):
        ask('%s: improvement from the scout warning' % name,
            lambda m, a=none, b=scout: percent(m, a, b), '%', groups=cells(none, scout))
        ask('%s: improvement from the reference warning' % name,
            lambda m, a=none, b=reference: percent(m, a, b), '%', groups=cells(none, reference))
        ask("%s: share of the reference warning's benefit that the scout gets" % name,
            lambda m, a=none, b=scout, c=reference:
            100 * (pooled(m, a) - pooled(m, b)) / (pooled(m, a) - pooled(m, c)),
            'share %', groups=cells(none, scout, reference))
        for gust in gusts:
            ask('%s, %s only: improvement from the scout warning' % (name, gust),
                lambda m, a=none, b=scout, g=gust: percent(m, a, b, [g]), '%',
                groups=cells(none, scout, only=[gust]))
        if {'G-fast', 'G-slow'} <= set(gusts):
            ask('%s: G-fast improvement minus G-slow improvement' % name,
                lambda m, a=none, b=scout: percent(m, a, b, ['G-fast']) - percent(m, a, b, ['G-slow']),
                '% points', 'above', groups=cells(none, scout, only=['G-fast', 'G-slow']),
                family='secondary')
    ask('Does a scout warning help learning more than PID? (improvement, learning minus PID)',
        lambda m: percent(m, 'T4', 'T5') - percent(m, 'T1', 'T2'), '% points',
        status='proposed', groups=cells('T1', 'T2', 'T4', 'T5'))

    if not settings.is_unknown('analysis.delay_sweep_gust'):
        gust, near = settings.get('analysis.delay_sweep_gust'), near_spacing(settings)
        ask('Scout warning at 600 ms added delay: benefit (above 0 helps, below 0 hurts)',
            lambda m: m['T4', gust, 0, s] - m['T5', gust, 600, s], 'cm', 'below',
            groups=[('T4', gust, 0, s), ('T5', gust, 600, s)], family='secondary')
        for test, name in (('T5', 'scout'), ('T6', 'reference')):
            ask('Spacing: improvement from the %s warning at %.2f m minus at %.2f m' % (name, near, s),
                lambda m, t=test: 100 * (1 - m[t, gust, 0, near] / m['T4', gust, 0, near])
                - 100 * (1 - m[t, gust, 0, s] / m['T4', gust, 0, s]), '% points',
                groups=[(t, gust, 0, d) for t in ('T4', test) for d in (near, s)])
    return out


def verdict(question, low, high):
    if question.unit == 'share %' or not question.expect:
        return ''
    if not (np.isfinite(low) and np.isfinite(high)):
        return 'not enough data'
    hit, miss = (high < 0, low > 0) if question.expect == 'below' else (low > 0, high < 0)
    return 'yes, as expected' if hit else 'the opposite' if miss else 'not shown'


VERSIONS = [      # (measure, what it is, status)
    ('average_cm', 'average deviation', 'approved'),
    ('peak_cm', 'peak deviation', 'proposed'),
    ('kept_average_cm', 'average deviation, stops and tilt-limit gusts kept', 'proposed'),
    ('kept_peak_cm', 'peak deviation, stops and tilt-limit gusts kept', 'proposed')]


class Results:
    """Everything worked out from the gust table."""

    def __init__(self, rows, settings):
        self.settings, self.rows = settings, rows
        self.count, self.seed = settings.get('analysis.resamples'), settings.get('analysis.random_seed')
        self.confidence = settings.get('analysis.confidence')
        self.primary = settings.get('analysis.primary_gusts')
        self.rows = [r for r in rows if r['gust_type'] in self.primary]   # never G-med
        self.answers = self._answers()
        self.delays, self.crossing = self._delay_curve()

    def drawn(self, measure):
        rows = []
        for r in self.rows:
            if measure.startswith('kept'):
                value = r[measure[5:]] if r['valid'] else r.get(measure)
            else:
                value = r.get(measure) if r['valid'] else None
            rows.append(r | {'value': value})
        groups = Groups(rows, key, 'value')
        return groups, {'gusts': groups.draw_by_gust(self.count, self.seed),
                        'flights': groups.draw_by_flight(self.count, self.seed)}

    def _answers(self):
        table = []
        for measure, label, status in VERSIONS:
            groups, draws = self.drawn(measure)
            means = groups.means()
            if measure == 'average_cm':
                self.groups, self.means, self.draws = groups, means, draws
            for q in questions(self.settings):
                if any(g not in means for g in q.groups):
                    continue
                for how in ('gusts', 'flights'):
                    with np.errstate(invalid='ignore', divide='ignore'):
                        drawn = q.work_out(draws[how])
                    low, high = interval(drawn, self.confidence)
                    approved = (status, how, q.status) == ('approved', 'gusts', 'approved')
                    row = {'question': q.name, 'measure': label, 'redrawn_by': how,
                           'status': 'approved' if approved else 'proposed',
                           'answer': float(q.work_out(means)), 'low': low, 'high': high,
                           'unit': q.unit, 'as_expected': verdict(q, low, high),
                           'p': None, 'p_after_holm': None, 'holm_status': '',
                           'smallest_group': min(len(groups.values[g]) for g in q.groups),
                           'note': ''}
                    if q.family:
                        # The plan makes the secondary tests one-sided. The main ones have no
                        # p-value in the plan, so those are two-sided, which is stricter.
                        row['p'] = p_value(drawn, q.expect if q.family == 'secondary' else 'both')
                        row['holm_status'] = ('approved' if q.family == 'secondary' and approved
                                              else 'proposed')
                    if q.unit == 'share %':
                        row['note'] = self._share_note(q, draws[how])
                    row['_family'] = (q.family, measure, how) if q.family else None
                    table.append(row)
        for family in {r['_family'] for r in table if r['_family']}:
            members = [r for r in table if r['_family'] == family]
            for r, p in zip(members, holm([r['p'] for r in members])):
                r['p_after_holm'] = p
        for r in table:
            del r['_family']
        return table

    def _share_note(self, q, draws):
        """A share means nothing if the reference warning itself doesn't clearly help."""
        none, reference = q.groups[0][0], q.groups[-1][0]
        benefit = sum(draws[none, g, d, s] - draws[reference, g, d, s]
                      for t, g, d, s in q.groups if t == none)
        low, _ = interval(benefit, self.confidence)
        return '' if low > 0 else "don't use: the reference warning's benefit isn't clearly above 0"

    # ---------- benefit against delay ----------

    def _delay_curve(self):
        if self.settings.is_unknown('analysis.delay_sweep_gust'):
            return [], None
        gust, s = self.settings.get('analysis.delay_sweep_gust'), main_spacing(self.settings)
        base = ('T4', gust, 0, s)
        table = []
        if base not in self.means:
            return [], None
        for test, name in (('T5', 'scout'), ('T6', 'reference')):
            for delay in self.settings.get('warning.allowed_added_delays_ms'):
                group = (test, gust, delay, s)
                if group in self.means:
                    row = {'warning': name, 'added_delay_ms': delay, 'gust_type': gust,
                           'benefit_cm': self.means[base] - self.means[group]}
                    for how in ('gusts', 'flights'):
                        row['low_by_' + how], row['high_by_' + how] = interval(
                            self.draws[how][base] - self.draws[how][group], self.confidence)
                    table.append(row | {'gusts': len(self.groups.values[group])})
        scout = [r['added_delay_ms'] for r in table if r['warning'] == 'scout']
        if len(scout) < 3 or 0 not in scout:
            return table, None
        x = np.array(scout, dtype=float)
        point = np.array([r['benefit_cm'] for r in table if r['warning'] == 'scout'])
        info = {'gust_type': gust, 'delays': scout}
        for how in ('gusts', 'flights'):
            d = self.draws[how]
            curves = np.column_stack([d[base] - d['T5', gust, delay, s] for delay in scout])
            curves = curves[np.isfinite(curves).all(axis=1)]
            slopes = np.polyfit(x, curves.T, 1)[0]
            info[how] = {
                'crossing': interval(first_crossing(x, curves), self.confidence),
                'no_crossing_share': float(np.mean(~np.isfinite(first_crossing(x, curves)))),
                'line_crossing': interval(line_crossing(x, curves), self.confidence),
                'line_no_crossing_share': float(np.mean(~np.isfinite(line_crossing(x, curves)))),
                'slope': tuple(100 * v for v in interval(slopes, self.confidence))}
        info['crossing'] = float(first_crossing(x, point[None])[0])
        info['line_crossing'] = float(line_crossing(x, point[None])[0])
        info['slope'] = 100 * float(np.polyfit(x, point, 1)[0])
        info['starts_positive'] = bool(point[0] > 0)
        return table, info

    # ---------- other tables ----------

    def group_table(self):
        out = []
        for group in sorted(self.means):
            v = self.groups.values[group]
            low, high = interval(self.draws['gusts'][group], self.confidence)
            rows = [r for r in self.rows if r['valid'] and key(r) == group]
            never, late = (np.mean([test(r['recovery_s']) for r in rows])
                           for test in (math.isnan, math.isinf))
            times = [r['recovery_s'] for r in rows if math.isfinite(r['recovery_s'])]
            out.append({'group': group_name(group), 'test': NAMES[group[0]], 'gust_type': group[1],
                        'added_delay_ms': group[2], 'spacing_m': group[3], 'valid_gusts': len(v),
                        'average_cm': v.mean(), 'low': low, 'high': high,
                        'spread_cm': v.std(ddof=1) if len(v) > 1 else float('nan')}
                       | {name: float(np.nanmean([r[name] for r in rows])) for name in (
                           'peak_cm', 'average_along_cm', 'average_across_cm',
                           'average_downwind_cm', 'average_sideways_cm', 'average_height_cm',
                           'error_variance_cm2', 'peak_command_tilt_deg')}
                       | {'recovery_s_when_recovered': float(np.median(times)) if times else None,
                          'not_recovered_percent': 100 * late, 'never_left_band_percent': 100 * never})
        return out

    def outcome_table(self):
        """Stops and discards for each condition, so thrown-out gusts can't hide a result."""
        out = []
        for group in sorted({key(r) for r in self.rows}):
            rows = [r for r in self.rows if key(r) == group]
            bad = sum(r['bad_gust'] for r in rows)
            low, high = share_interval(bad, len(rows), self.confidence)
            thrown = sum(not r['valid'] for r in rows)
            row = {'group': group_name(group), 'tried': len(rows), 'valid': len(rows) - thrown,
                   'thrown_out_percent': 100 * thrown / len(rows),
                   'refly_whole_group': 'yes' if thrown / len(rows) > self.settings.get(
                       'analysis.max_discard_share') else '',
                   'stop_or_tilt_limit': bad, 'stop_or_tilt_limit_percent': 100 * bad / len(rows),
                   'low': 100 * low, 'high': 100 * high}
            for reason in sorted({x for r in self.rows for x in r['reasons'].split()}):
                row[reason] = sum(reason in r['reasons'].split() for r in rows)
            out.append(row)
        return out

    def battery_table(self):
        """Does a fuller battery change the error? Voltage is centered inside each group (plan, 24)."""
        out = []
        sets = [('all main gusts', PID + LEARNING), ('no warning', ('T1', 'T4')),
                ('scout warning', ('T2', 'T5')), ('reference warning', ('T3', 'T6'))]
        s = main_spacing(self.settings)
        for name, tests in sets:
            cells = {}
            for r in self.rows:
                if r['valid'] and r['test'] in tests and r['added_delay_ms'] == 0 and key(r)[3] == s:
                    cells.setdefault(key(r), []).append((r['battery_v'], r['average_cm']))
            rng = np.random.default_rng(self.seed)
            top = bottom = 0.0
            draws_top, draws_bottom = np.zeros(self.count), np.zeros(self.count)
            for group in sorted(cells):
                v, e = np.array(cells[group]).T
                top += np.sum((v - v.mean()) * (e - e.mean()))
                bottom += np.sum((v - v.mean()) ** 2)
                pick = rng.integers(0, len(v), (self.count, len(v)))
                dv = v[pick] - v[pick].mean(axis=1, keepdims=True)
                draws_top += (dv * e[pick]).sum(axis=1)
                draws_bottom += (dv ** 2).sum(axis=1)
            if bottom > 0:
                with np.errstate(invalid='ignore', divide='ignore'):
                    low, high = interval(draws_top / draws_bottom / 10, self.confidence)
                out.append({'gusts': name, 'cm_per_0.1_V': top / bottom / 10, 'low': low, 'high': high})
        return out

    def power_table(self):
        """The smallest improvement this many gusts would usually catch."""
        out = []
        for test in PID + LEARNING:
            rows = [r for r in self.group_table() if r['test'] == NAMES[test]
                    and r['added_delay_ms'] == 0 and r['valid_gusts'] > 1]
            for r in rows:
                share = r['spread_cm'] / r['average_cm']
                out.append({'group': r['group'], 'spread_percent': 100 * share,
                            'one_question': smallest_effect_percent(share, r['valid_gusts'], self.settings),
                            'three_questions': smallest_effect_percent(share, r['valid_gusts'],
                                                                       self.settings, 3)})
        return out


def first_crossing(x, curves):
    """Where each curve first changes sign, on a straight line between two delays (plan, 20).

    nan: it never crosses inside the tested range. We never guess beyond it.
    """
    a, b = curves[:, :-1], curves[:, 1:]
    change = (a * b <= 0) & (a != 0)
    has = change.any(axis=1)
    i = np.argmax(change, axis=1)
    rows = np.arange(len(curves))
    left, right = a[rows, i], b[rows, i]
    with np.errstate(invalid='ignore', divide='ignore'):
        where = x[i] + (x[i + 1] - x[i]) * left / (left - right)
    return np.where(has, where, np.nan)


def line_crossing(x, curves):
    """Where one straight line through all delays reaches zero. Steadier, but only proposed."""
    slope, start = np.polyfit(x, curves.T, 1)
    with np.errstate(invalid='ignore', divide='ignore'):
        where = -start / slope
    return np.where((slope < 0) & (where >= x[0]) & (where <= x[-1]), where, np.nan)
