"""Compares the conditions and says how sure we can be.

How the error bars work ("bootstrap"): pretend we could redo the experiment.
Draw gusts at random from the ones we have, with repeats allowed, until we have
as many as before. Work out the answer again. Do that 10,000 times. The
middle 95% of those answers is the 95% confidence interval.

The approved plan draws single gusts, so that is the main answer ("gust"). But
gusts in one flight share a battery and the same drift, so they aren't fully
separate pieces of evidence. Drawing whole flights ("flight") allows for that. We
always show it next to the main answer. setting: analysis.resample_by
"""

from collections import namedtuple

import numpy as np

from analysis.logs import Condition

Estimate = namedtuple('Estimate', 'name label unit value low high p_two_sided p_more p_less '
                                  'gusts flights shared_flights redraws_used note')
CONTROLLERS = ('pid', 'learning')
CALLED = {'pid': 'PID', 'learning': 'learning controller'}


class Table:
    """All valid gusts: which condition and flight each belongs to, and its outcomes."""

    def __init__(self, gusts):
        self.gusts = gusts
        self.conditions = sorted({g['condition'] for g in gusts})
        self.place = {c: i for i, c in enumerate(self.conditions)}
        flights = sorted({g['flight'] for g in gusts})
        self.in_condition = np.array([self.place[g['condition']] for g in gusts], dtype=int)
        self.in_flight = np.array([flights.index(g['flight']) for g in gusts], dtype=int)
        self.flights = len(flights)

    def outcome(self, name):
        return np.array([g[name] for g in self.gusts], dtype=float)

    def counts(self):
        """Gusts in each flight (rows) and condition (columns)."""
        n = np.zeros((self.flights, len(self.conditions)))
        np.add.at(n, (self.in_flight, self.in_condition), 1)
        return n

    def averages(self, name):
        sums = np.bincount(self.in_condition, self.outcome(name), len(self.conditions))
        return sums / np.bincount(self.in_condition, minlength=len(self.conditions))

    def redrawn_averages(self, name, how, times, seed):
        """The average of every condition in every redraw: (times, conditions)."""
        dice, values = np.random.default_rng(seed), self.outcome(name)
        if how == 'flight':
            sums = np.zeros((self.flights, len(self.conditions)))
            np.add.at(sums, (self.in_flight, self.in_condition), values)
            drawn = dice.multinomial(self.flights, np.full(self.flights, 1 / self.flights), times)
            with np.errstate(invalid='ignore', divide='ignore'):
                return (drawn @ sums) / (drawn @ self.counts())
        if how != 'gust':
            raise ValueError('analysis.resample_by has to be flight or gust')
        result = np.empty((times, len(self.conditions)))
        for i in range(len(self.conditions)):
            mine = values[self.in_condition == i]
            drawn = dice.multinomial(len(mine), np.full(len(mine), 1 / len(mine)), times)
            result[:, i] = drawn @ mine / len(mine)
        return result


# ---------- What gets worked out from the averages ----------
# Each one works on a single set of averages and on 10,000 redraws at once.
# m(condition) looks up the average of that condition.

def none_minus(controller, warning, gust, delay_ms=0, spacing='main'):
    """Benefit of a warning in cm. Above zero means the warning helped."""
    return lambda m: (m(Condition(controller, 'none', 0, gust, spacing))
                      - m(Condition(controller, warning, delay_ms, gust, spacing)))


def percent(controller, warning, gust, delay_ms=0, spacing='main'):
    benefit = none_minus(controller, warning, gust, delay_ms, spacing)
    return lambda m: 100 * benefit(m) / m(Condition(controller, 'none', 0, gust, spacing))


def equal_weight(parts):
    """Average over the gust types. Each type counts the same, however many gusts it has."""
    return lambda m: sum(part(m) for part in parts) / len(parts)


def minus(a, b):
    return lambda m: a(m) - b(m)


def share(scout, reference):
    """The part of the reference warning's benefit that the scout gets, in percent."""
    def work_out(m):
        top, bottom = np.asarray(scout(m), float), np.asarray(reference(m), float)
        with np.errstate(divide='ignore', invalid='ignore'):
            # If a redraw says the reference didn't help, the share has no upper limit.
            return np.where(bottom > 0, 100 * top / bottom, np.sign(top) * np.inf)
    return work_out


def line_through(delays, parts):
    """Slope and height of the straight line that fits the benefit at all delays."""
    x = np.array(delays, float)

    def fit(m):
        y = np.stack([np.asarray(part(m), float) for part in parts], axis=-1)
        slope = ((y - y.mean(axis=-1, keepdims=True)) * (x - x.mean())).sum(axis=-1) / (
            (x - x.mean()) ** 2).sum()
        return slope, y.mean(axis=-1) - slope * x.mean()
    return fit


def october_crossing(delays, benefits):
    """Where the benefit first goes from above zero to zero or below. nan if it doesn't."""
    for (d1, b1), (d2, b2) in zip(zip(delays, benefits), zip(delays[1:], benefits[1:])):
        if b1 > 0 >= b2:
            return d1 + (d2 - d1) * b1 / (b1 - b2)
    return np.nan


def line_crossing(delays, slope, height):
    """The same, from the fitted line. nan if it is outside the tested delays."""
    with np.errstate(divide='ignore', invalid='ignore'):
        cross = np.where(slope < 0, -height / slope, np.nan)
    return np.where((cross >= delays[0]) & (cross <= delays[-1]), cross, np.nan)


def holm(p_values):
    """Holm's correction: testing several things makes a lucky hit likelier, so ask for more."""
    result, worst = {}, 0.0
    for i, name in enumerate(sorted(p_values, key=p_values.get)):
        worst = max(worst, min(1.0, (len(p_values) - i) * p_values[name]))
        result[name] = worst
    return result


class Analysis:
    def __init__(self, gusts, settings, outcome='average_cm', resample=None):
        get = settings.get
        self.settings, self.outcome = settings, outcome
        self.table = Table(gusts)
        self.main_gusts = get('analysis.primary_gusts')
        self.sweep = get('analysis.delay_sweep_gust')
        self.delays = [0] + [d for d in get('warning.allowed_added_delays_ms') if d > 0]
        self.now = self.table.averages(outcome)
        self.redrawn = self.table.redrawn_averages(
            outcome, resample or get('analysis.resample_by'), get('analysis.resamples'),
            get('analysis.random_seed'))
        self.side = 100 * (1 - get('analysis.confidence')) / 2

    def has(self, conditions):
        return all(c in self.table.place for c in conditions)

    def interval(self, values):
        values = np.sort(values[~np.isnan(values)])
        if not len(values):
            return np.nan, np.nan
        # 'nearest' keeps "no upper limit" as it is, instead of averaging with it.
        return tuple(np.percentile(values, [self.side, 100 - self.side], method='nearest'))

    def estimate(self, name, label, unit, work_out, conditions):
        """One answer with its error bar. None if one of its conditions was never flown."""
        if not self.has(conditions):
            return None
        place = self.table.place
        value = float(work_out(lambda c: self.now[place[c]]))
        redrawn = np.asarray(work_out(lambda c: self.redrawn[:, place[c]]), float)
        used = redrawn[~np.isnan(redrawn)]
        low, high = self.interval(redrawn)
        # How often a redraw lands on the wrong side of zero. Small means unlikely to be luck.
        p_more = (1 + np.sum(used <= 0)) / (1 + len(used))      # for "more than zero"
        p_less = (1 + np.sum(used >= 0)) / (1 + len(used))      # for "less than zero"
        counts = self.table.counts()[:, [place[c] for c in conditions]]
        flights = int((counts.sum(axis=1) > 0).sum())
        # A flight compares two sides fairly only if it flew both. Gust type isn't a side.
        sides = [c._replace(gust='') for c in conditions]
        flown = np.stack([(counts[:, [x == side for x in sides]] > 0).any(axis=1)
                          for side in sorted(set(sides))])
        together = int((flown.sum(axis=0) > 1).sum())
        note = ''
        if flights < self.settings.get('analysis.min_flights'):
            note = 'only %d flights, so the error bar is rough' % flights
        if not together:
            note += ('%sno flight had both sides, so only the whole-flight error bar can be '
                     'trusted' % (', and ' if note else ''))
        return Estimate(name, label, unit, value, low, high, min(1.0, 2 * min(p_more, p_less)),
                        p_more, p_less, int(counts.sum()), flights, together, len(used), note)

    # ---------- the list of answers, fixed before any data ----------

    def compare(self, name, label, controller, warning, gusts, spacing='main', delay_ms=0):
        """A warning against no warning, in cm and in percent."""
        needs = [Condition(controller, w, d, g, spacing) for g in gusts
                 for w, d in (('none', 0), (warning, delay_ms))]
        args = [(controller, warning, g, delay_ms, spacing) for g in gusts]
        return [self.estimate(name + '_cm', label, 'cm',
                              equal_weight([none_minus(*a) for a in args]), needs),
                self.estimate(name + '_percent', label, '%',
                              equal_weight([percent(*a) for a in args]), needs)]

    def main(self):
        """The main comparison, from Addendum 1 sections 1 and 4."""
        result, gusts = [], self.main_gusts
        for c in CONTROLLERS:
            for w in ('scout', 'reference'):
                result += self.compare('%s_%s' % (w, c), '%s warning, %s' % (w, CALLED[c]),
                                       c, w, gusts)
        for c in CONTROLLERS:
            result.append(self.share_of(c))
        pid = [Condition('pid', 'none', 0, g, 'main') for g in gusts]
        learning = [Condition('learning', 'none', 0, g, 'main') for g in gusts]
        pairs = list(zip(pid, learning))
        label = 'learning controller instead of PID, no warning'
        result.append(self.estimate('learning_vs_pid_cm', label, 'cm', equal_weight(
            [lambda m, p=p, q=q: m(p) - m(q) for p, q in pairs]), pid + learning))
        result.append(self.estimate('learning_vs_pid_percent', label, '%', equal_weight(
            [lambda m, p=p, q=q: 100 * (m(p) - m(q)) / m(p) for p, q in pairs]), pid + learning))
        return [e for e in result if e]

    def extra_for_learning(self):
        """Does a warning help the learning controller more than PID? Not in the plan.

        It compares two differences, so it needs a bigger effect to be seen.
        """
        result = []
        for w in ('scout', 'reference'):
            parts = {c: equal_weight([percent(c, w, g) for g in self.main_gusts])
                     for c in CONTROLLERS}
            result.append(self.estimate(
                'extra_%s_points' % w, '%s warning, extra help for the learning controller' % w,
                'percentage points', minus(parts['learning'], parts['pid']),
                [Condition(c, x, 0, g, 'main') for c in CONTROLLERS for x in ('none', w)
                 for g in self.main_gusts]))
        return [e for e in result if e]

    def corrected(self):
        """The main comparisons with a stricter bar, because we test several at once."""
        names = self.settings.get('analysis.main_comparisons')
        found = {e.name: e for e in self.main() if e.name in names}
        after = holm({n: e.p_two_sided for n, e in found.items()})
        return [{'name': n, 'label': e.label, 'value': e.value, 'p_two_sided': e.p_two_sided,
                 'p_after_holm': after[n]} for n, e in found.items()]

    def share_of(self, c):
        gusts = self.main_gusts
        needs = [Condition(c, w, 0, g, 'main') for g in gusts
                 for w in ('none', 'scout', 'reference')]
        reference = equal_weight([none_minus(c, 'reference', g) for g in gusts])
        helped = self.estimate('', '', '', reference, needs)
        if helped is None:
            return None
        found = self.estimate('share_%s' % c, "scout's share of the reference benefit, %s"
                              % CALLED[c], '%', share(
                                  equal_weight([none_minus(c, 'scout', g) for g in gusts]),
                                  reference), needs)
        if not helped.low > 0:
            # Dividing by something that could be zero gives a number that means nothing.
            return found._replace(value=np.nan, low=np.nan, high=np.nan, p_two_sided=np.nan,
                                  p_more=np.nan, p_less=np.nan,
                                  note='not worked out: no clear reference benefit to share')
        return found

    def by_gust(self):
        result = []
        for c in CONTROLLERS:
            for w in ('scout', 'reference'):
                for g in self.main_gusts:
                    result += self.compare('%s_%s_%s' % (w, c, g), '%s warning, %s, %s'
                                           % (w, CALLED[c], g), c, w, [g])
        return [e for e in result if e]

    def by_delay(self):
        """Benefit at every added delay. Learning controller, one gust type."""
        result = []
        for w in ('scout', 'reference'):
            for d in self.delays:
                result += self.compare('%s_%dms' % (w, d), '%s warning, %d ms late' % (w, d),
                                       'learning', w, [self.sweep], delay_ms=d)
        parts = [none_minus('learning', 'scout', self.sweep, d) for d in self.delays]
        fit = line_through(self.delays, parts)
        needs = [Condition('learning', 'none', 0, self.sweep, 'main')] + [
            Condition('learning', 'scout', d, self.sweep, 'main') for d in self.delays]
        result.append(self.estimate('slope_cm_per_100ms', 'benefit change for each extra 100 ms',
                                    'cm', lambda m: 100 * fit(m)[0], needs))
        return [e for e in result if e]

    def crossing(self):
        """The delay where the scout stops helping, by both methods."""
        parts = [none_minus('learning', 'scout', self.sweep, d) for d in self.delays]
        needs = [Condition('learning', 'none', 0, self.sweep, 'main')] + [
            Condition('learning', 'scout', d, self.sweep, 'main') for d in self.delays]
        if not self.has(needs):
            return []
        place, fit = self.table.place, line_through(self.delays, parts)

        def now(c):
            return self.now[place[c]]

        def redrawn(c):
            return self.redrawn[:, place[c]]
        curves = np.stack([part(redrawn) for part in parts], axis=-1)
        curves = curves[~np.isnan(curves).any(axis=1)]
        slope, height = fit(redrawn)
        ways = {'october': (october_crossing(self.delays, [p(now) for p in parts]),
                            np.array([october_crossing(self.delays, row) for row in curves])),
                'line': (float(line_crossing(self.delays, *fit(now))),
                         line_crossing(self.delays, slope, height))}
        result, predicted = [], self.settings.get('analysis.predicted_crossing_ms')
        allowed = self.settings.get('analysis.crossing_within_ms')
        # With no clear benefit to begin with, there is nothing that could stop helping.
        starts_clear = self.interval(parts[0](redrawn))[0] > 0
        for method, (value, many) in ways.items():
            low, high = self.interval(many)
            alone = value
            note = 'no crossing within the tested range' if np.isnan(value) else ''
            if not starts_clear:
                value = low = high = np.nan
                note = 'not worked out: no clear benefit at 0 ms, so nothing can stop helping%s' % (
                    '' if np.isnan(alone) else '. Without that check it would say %.0f ms' % alone)
            result.append({
                'method': method, 'main_method': int(
                    method == self.settings.get('analysis.delay_method')),
                'crossing_ms': value, 'low_ms': low, 'high_ms': high,
                'without_the_check_ms': alone, 'predicted_ms': predicted, 'within_plan': int(abs(value - predicted) <= allowed),
                'redraws_without_crossing_percent': 100 * float(np.isnan(many).mean()),
                'note': note})
        return result

    def spacing(self):
        """0.75 m against 1.5 m apart. Learning controller, one gust type."""
        result, g = [], self.sweep
        for w in ('scout', 'reference'):
            for s in ('main', 'near'):
                result += self.compare('%s_%s' % (w, s), '%s warning, %s spacing' % (w, s),
                                       'learning', w, [g], spacing=s)
            needs = [Condition('learning', x, 0, g, s) for x in ('none', w)
                     for s in ('main', 'near')]
            result.append(self.estimate(
                '%s_near_minus_main_percent' % w, '%s warning, near minus main' % w, '%',
                minus(percent('learning', w, g, spacing='near'), percent('learning', w, g)),
                needs))
        return [e for e in result if e]

    def october_leftovers(self, crossings):
        """October tests that could still be run. The team decides which ones stay (F8)."""
        result, wanted = [], self.settings.get('analysis.holm_tests')
        for c in CONTROLLERS:
            fast, slow = 'G-fast', 'G-slow'
            result.append((self.estimate(
                'fast_vs_slow_' + c, 'extra benefit in fast gusts over slow ones, ' + CALLED[c],
                '%', minus(percent(c, 'scout', fast), percent(c, 'scout', slow)),
                [Condition(c, w, 0, g, 'main') for w in ('none', 'scout')
                 for g in (fast, slow)]), 'more than zero'))
        last = self.delays[-1]
        late = self.estimate(
            'late_warning_harm', 'benefit of a warning %d ms late' % last, 'cm',
            none_minus('learning', 'scout', self.sweep, last),
            [Condition('learning', 'none', 0, self.sweep, 'main'),
             Condition('learning', 'scout', last, self.sweep, 'main')])
        main = next((c for c in crossings if c['main_method']), None)
        # The plan: not testable if the benefit is still there at the last delay. A warning that
        # never helped at all, or that hurts from the start, IS a test, and the answer is shown.
        early = self.estimate('', '', '', none_minus('learning', 'scout', self.sweep),
                              [Condition('learning', w, 0, self.sweep, 'main')
                               for w in ('none', 'scout')])
        if late and main and early.value > 0 and not main['without_the_check_ms'] < last:
            late = late._replace(note='not testable: the benefit did not run out before %d ms'
                                      % last)
        result.append((late, 'less than zero'))
        rows = []
        for e, expected in result:
            if e:
                p = e.p_less if expected == 'less than zero' else e.p_more
                rows.append(e._asdict() | {'october_expected': expected, 'p_one_sided': p})
        family = {r['name']: r['p_one_sided'] for r in rows
                  if r['name'] in wanted and not r['note'].startswith('not testable')}
        corrected = holm(family)
        for r in rows:
            r['p_after_holm'] = corrected.get(r['name'], '')
        return rows


HEADLINES = ('scout_pid_percent', 'scout_learning_percent', 'learning_vs_pid_percent',
             'share_pid', 'share_learning')


def headlines(gusts, settings, **how):
    return {e.name: e for e in Analysis(gusts, settings, **how).main() if e.name in HEADLINES}


def second_looks(valid, tilted, stopped, settings):
    """Do the main answers survive if we make the choices differently?

    valid: the gusts that count. tilted: thrown out only for the tilt limit.
    stopped: landed because the follower went too far, scored at the landing limit.
    """
    looks = [('as planned', valid, {}),
             ('peak error instead of average', valid, {'outcome': 'peak_cm'}),
             ('resample single gusts', valid, {'resample': 'gust'}),
             ('resample whole flights', valid, {'resample': 'flight'}),
             ('put tilt-limit gusts back in', valid + tilted, {}),
             ('put tilt-limit and landed gusts back in', valid + tilted + stopped, {})]
    learned = [g for g in valid if not g.get('learning_off')]
    if len(learned) < len(valid) and ({g['condition'] for g in learned}
                                      == {g['condition'] for g in valid}):
        looks.append(('leave out gusts where the learning part switched off', learned, {}))
    batteries = sorted({g['follower_battery_id'] for g in valid})
    if len(batteries) > 1:
        looks += [('leave out battery ' + b,
                   [g for g in valid if g['follower_battery_id'] != b], {}) for b in batteries]
    return [{'look': look, 'gusts': len(gusts)} | {
        k: getattr(e, k) for k in ('name', 'value', 'low', 'high')}
        for look, gusts, how in looks for e in headlines(gusts, settings, **how).values()]


def battery_effect(gusts, settings):
    """Does a lower battery mean more error, and does it change how much the scout helps?

    Section 24 of the plan asks the second question. It was written for two followers in the same
    gust. With one follower we compare how the error changes with and without a warning.

    Voltage and error are both compared with the average of their own condition,
    so a condition that happened to fly on fuller batteries can't fake a trend.
    """
    table = Table(gusts)
    volts, error = table.outcome('follower_battery_v'), table.outcome('average_cm')
    dice = np.random.default_rng(settings.get('analysis.random_seed'))
    times = settings.get('analysis.resamples')

    def slope(weight):
        """weight: (redraws, gusts). How often each gust was drawn."""
        place = np.eye(len(table.conditions))[table.in_condition]
        n = weight @ place
        with np.errstate(invalid='ignore', divide='ignore'):
            v0, e0 = (weight * volts) @ place / n, (weight * error) @ place / n
        v = volts - np.nan_to_num(v0)[:, table.in_condition]
        e = error - np.nan_to_num(e0)[:, table.in_condition]
        with np.errstate(invalid='ignore', divide='ignore'):
            return (weight * v * e).sum(axis=1) / (weight * v * v).sum(axis=1)

    if len(gusts) < 3 or np.ptp(volts) == 0:
        return []
    many, step, benefit = [], 250, []          # a few at a time, so it fits in memory
    main = np.array([g['condition'].delay_ms == 0 and g['condition'].spacing == 'main'
                     for g in gusts])
    sides = [(main & np.array([g['condition'].warning == w for g in gusts])).astype(float)
             for w in ('none', 'scout')]
    both = all(np.ptp(volts[side > 0]) > 0 for side in sides if side.any()) and all(
        side.sum() > 2 for side in sides)
    for start in range(0, times, step):
        drawn = dice.multinomial(table.flights, np.full(table.flights, 1 / table.flights),
                                 min(step, times - start)).astype(float)
        weight = drawn[:, table.in_flight]
        many.append(slope(weight))
        if both:
            benefit.append(slope(weight * sides[0]) - slope(weight * sides[1]))
    side = 100 * (1 - settings.get('analysis.confidence')) / 2
    low, high = np.nanpercentile(np.concatenate(many), [side, 100 - side])
    rows = [{'what': 'change in average error for 0.1 V less battery', 'unit': 'cm',
             'value': -0.1 * float(slope(np.ones((1, len(gusts))))[0]),
             'low': -0.1 * high, 'high': -0.1 * low, 'gusts': len(gusts)}]
    if both:
        low, high = np.nanpercentile(np.concatenate(benefit), [side, 100 - side])
        value = slope(sides[0][None])[0] - slope(sides[1][None])[0]
        rows.append({'what': "change in the scout's benefit for 0.1 V less battery", 'unit': 'cm',
                     'value': -0.1 * float(value), 'low': -0.1 * high, 'high': -0.1 * low,
                     'gusts': int(sides[0].sum() + sides[1].sum())})
    return rows


def in_words(e):
    """One honest sentence about an estimate."""
    if not np.isfinite(e.value):
        return '%s: %s' % (e.label, e.note or 'not known')
    size = '%.3g%s (95%% interval %.3g to %.3g)' % (
        e.value, '%' if e.unit == '%' else ' ' + e.unit, e.low, e.high)
    if e.name.startswith('share'):
        verdict = 'read this as a range, not a number'
    elif e.low > 0:
        verdict = 'clearly above zero'
    elif e.high < 0:
        verdict = 'clearly below zero'
    else:
        verdict = 'could be zero, so not a clear effect'
    return '%s: %s, %s%s' % (e.label, size, verdict, '. Note: ' + e.note if e.note else '')
