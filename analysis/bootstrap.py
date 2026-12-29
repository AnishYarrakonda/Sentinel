"""Error bars by redrawing the data (the "bootstrap").

If we flew the experiment again, we'd get slightly different gusts. We can't do
that 10,000 times, so we pretend: draw 80 gusts out of our 80, with repeats
allowed, and work out the answer again. The middle 95% of those answers is the
95% interval.

Two ways to draw:
  by gust     the approved plan, section 17: whole gusts, inside each group
  by flight   whole flights, with every gust in them. Gusts in one flight share a
              battery and a drift, so they're a bit alike. This way allows for that
"""

import math
from statistics import NormalDist

import numpy as np


class Groups:
    """Values split into groups, such as T5 with G-fast at 0 ms."""

    def __init__(self, rows, key, value):
        rows = [r for r in rows if value in r and r[value] is not None and np.isfinite(r[value])]
        self.values, self.flights, self.layer = {}, {}, {}
        for row in rows:
            self.values.setdefault(key(row), []).append(row[value])
            self.flights.setdefault(key(row), []).append(row['flight'])
            # Flights that couldn't hold the same tests are drawn separately.
            self.layer.setdefault(row['flight'], [row['spacing_m'], set()])[1].add(
                row['controller'])
        self.values = {k: np.array(v, dtype=float) for k, v in self.values.items()}

    def means(self):
        return {k: v.mean() for k, v in self.values.items()}

    def draw_by_gust(self, count, seed):
        rng = np.random.default_rng(seed)
        out = {}
        for key in sorted(self.values):
            v = self.values[key]
            out[key] = v[rng.integers(0, len(v), (count, len(v)))].mean(axis=1)
        return out

    def draw_by_flight(self, count, seed):
        rng = np.random.default_rng(seed)
        names = sorted(self.layer)
        place = {name: i for i, name in enumerate(names)}
        layers = {}
        for name in names:
            spacing, controllers = self.layer[name]
            layers.setdefault((spacing, tuple(sorted(controllers))), []).append(place[name])
        times = np.zeros((count, len(names)))       # how often each flight was drawn
        for members in layers.values():
            times[:, members] = rng.multinomial(len(members), [1 / len(members)] * len(members),
                                                size=count)
        out = {}
        for key, v in self.values.items():
            at = [place[f] for f in self.flights[key]]
            total = np.bincount(at, weights=v, minlength=len(names))
            number = np.bincount(at, minlength=len(names))
            with np.errstate(invalid='ignore', divide='ignore'):
                out[key] = (times @ total) / (times @ number)   # nan if it drew none of them
        return out


def interval(draws, confidence):
    """The middle 95% of the draws."""
    draws = draws[np.isfinite(draws)]
    if not len(draws):
        return float('nan'), float('nan')
    tail = 100 * (1 - confidence) / 2
    return tuple(float(v) for v in np.percentile(draws, [tail, 100 - tail]))


def p_value(draws, side):
    """How often the redrawn answer lands on the other side of zero.

    side: 'below' if we expect the answer below zero, 'above', or 'both'.
    The +1 keeps it from ever being exactly 0.
    """
    draws = draws[np.isfinite(draws)]
    if not len(draws):
        return float('nan')
    not_below = (np.sum(draws >= 0) + 1) / (len(draws) + 1)
    not_above = (np.sum(draws <= 0) + 1) / (len(draws) + 1)
    return float({'below': not_below, 'above': not_above,
                  'both': min(1.0, 2 * min(not_below, not_above))}[side])


def holm(p_values):
    """Holm's correction. The more questions we ask, the stricter each one gets."""
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    out, worst = [0.0] * len(p_values), 0.0
    for rank, i in enumerate(order):
        worst = max(worst, min(1.0, p_values[i] * (len(p_values) - rank)))
        out[i] = worst
    return out


def share_interval(hits, total, confidence):
    """Interval for a share such as 7 of 80 (Wilson's formula)."""
    if not total:
        return float('nan'), float('nan')
    z = NormalDist().inv_cdf(0.5 + confidence / 2)
    share = hits / total
    middle = share + z * z / (2 * total)
    half = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    return tuple((middle + s * half) / (1 + z * z / total) for s in (-1, 1))


def smallest_effect_percent(spread_share, per_group, settings, comparisons=1):
    """Smallest improvement we'd usually catch, in percent.

    spread_share is the gust-to-gust standard deviation divided by the average.
    """
    normal = NormalDist()
    wrong = (1 - settings.get('analysis.confidence')) / comparisons
    z = normal.inv_cdf(1 - wrong / 2) + normal.inv_cdf(settings.get('analysis.detection_chance'))
    return 100 * z * spread_share * math.sqrt(2 / per_group)
