"""A small learned model that picks how much to trust each warning. Simulation only.

    python -m sim.trust                  about 3 minutes
    python -m sim.trust --gusts 150      a quick look, about half a minute

The approved plan calls this the learned trust policy (section 29, and section 6.1 of the machine
learning addendum). It never flies in the main tests. docs/trust-model.md explains it in plain words.

What it does:
  1. Makes three separate sets of pretend gusts: training, validation and test.
  2. Flies every gust with 9 different trusts, so we know what each one would have led to.
  3. Trains 31 numbers to pick the trust with the smallest error.
  4. Compares it on the test set with the fixed trust gain, and with one if-then rule. The hope
     is that it wins. If it doesn't, it says so.

After the main experiment, put the measured values in sim/trust_ranges.toml and run it again. Until
then every number it prints is a PLACEHOLDER. It tests the code and is never a result.
"""

import argparse
import csv
import itertools
import json
import os

import numpy as np

from estimator.small_net import SmallNet
from sim.trust_gusts import (INPUTS, MOST_TRUST, TRUST_STEPS, Always, fly_all, load_ranges,
                             plan_gust, random_gust, still_guessed)

HIDDEN = 6                   # 3 inputs, 6 in the middle, 1 output: 31 numbers
ROUNDS, PATIENCE = 400, 40   # stop when the validation set hasn't improved for this many rounds
STARTS = 5                   # train from 5 random starts and keep the best on the validation set
RESAMPLES = 5000
# Each set has its own block of seeds, so no gust can be in two sets
FIRST_SEED = {'training': 0, 'validation': 100_000, 'test': 200_000, 'plan': 300_000,
              'tuning': 400_000, 'wrong': 500_000}
MAIN_GUSTS = ('G-fast', 'G-slow', 'G-asym')
DELAYS = (0, 100, 200, 300, 400, 500, 600)
# What if our ranges are wrong? The policies stay as they are, and only these test gusts change.
WRONG_GUESSES = {
    'wind pushes harder than we thought': {'wind_push_per_s': (1.1, 1.6)},
    'gusts travel slower than we thought': {'front_speed_share': (0.4, 0.6)},
    'the wind is stronger than we thought': {'wind_at_flaps_m_s': (3.0, 4.0)},
}


# ---------- The model ----------

class TrustNet:
    """Three numbers go in, one trust comes out. Call it like any other policy."""

    def __init__(self, net, middle, spread):
        self.net, self.middle, self.spread = net, np.array(middle), np.array(spread)

    def __call__(self, inputs):
        return float(self.many([inputs])[0])

    def many(self, inputs):
        return MOST_TRUST * self.net.run((np.array(inputs, float) - self.middle) / self.spread)[:, 0]

    def to_dict(self):
        return {'net': self.net.to_dict(), 'middle': self.middle.tolist(),
                'spread': self.spread.tolist(), 'inputs': list(INPUTS)}

    @staticmethod
    def from_dict(saved):
        return TrustNet(SmallNet.from_dict(saved['net']), saved['middle'], saved['spread'])


class IfThen:
    """One sentence: if this input is below the limit, use one trust, otherwise another."""

    def __init__(self, which, limit, below, above):
        self.which, self.limit, self.below, self.above = which, limit, below, above

    def __call__(self, inputs):
        return self.below if inputs[self.which] < self.limit else self.above

    def __str__(self):
        return 'if %s is below %.4g, trust %.2f, otherwise %.2f' % (
            INPUTS[self.which], self.limit, self.below, self.above)


def error_at(errors, trust):
    """The error at any trust, on a straight line between the two nearest ones we flew."""
    errors, trust = np.asarray(errors), np.asarray(trust, float)
    place = np.clip(trust / TRUST_STEPS[1], 0, len(TRUST_STEPS) - 1)
    left = np.minimum(place.astype(int), len(TRUST_STEPS) - 2)
    row = np.arange(len(errors))
    return errors[row, left] + (place - left) * (errors[row, left + 1] - errors[row, left])


def uphill(out, errors):
    """For training: how much the error grows if the trust goes up a little."""
    place = np.clip(out[:, 0], 0, 1) * (len(TRUST_STEPS) - 1)
    left = np.minimum(place.astype(int), len(TRUST_STEPS) - 2)
    row = np.arange(len(errors))
    return ((errors[row, left + 1] - errors[row, left]) * (len(TRUST_STEPS) - 1))[:, None]


def train_net(training, validation, seed=0):
    """training and validation are each (inputs, errors). Returns (policy, validation error)."""
    inputs, errors = training
    middle, spread = inputs.mean(axis=0), inputs.std(axis=0)
    best = [np.inf, None, 0]
    net = SmallNet([inputs.shape[1], HIDDEN, 1], ['tanh', 'logsig'], seed)

    def check(number):
        policy = TrustNet(net, middle, spread)
        error = error_at(validation[1], policy.many(validation[0])).mean()
        if error < best[0]:
            best[:] = error, TrustNet(net.copy(), middle, spread), number
        return number - best[2] >= PATIENCE
    net.train((inputs - middle) / spread, errors, uphill, ROUNDS, batch=64, rate=1e-2, seed=seed,
              after_round=check)
    return best[1], best[0]


def best_fixed(errors):
    """The one trust with the smallest average error, to the nearest 0.05."""
    choices = np.linspace(0, MOST_TRUST, 41)
    return round(float(min(choices, key=lambda t: np.interp(
        t, TRUST_STEPS, np.mean(errors, axis=0)))), 2)


def best_if_then(inputs, errors):
    """Try every input and 19 limits for each. The training set picks."""
    found = []
    for which in range(len(INPUTS)):
        for limit in np.quantile(inputs[:, which], np.linspace(0.05, 0.95, 19)):
            below = inputs[:, which] < limit
            if below.all() or not below.any():
                continue
            rule = IfThen(which, float(limit), best_fixed(errors[below]),
                          best_fixed(errors[~below]))
            found.append((error_at(errors, [rule(i) for i in inputs]).mean(), len(found), rule))
    return min(found)[2]


# ---------- Making the gust sets ----------

def fly_grid(gusts, ranges):
    """Fly with every trust in TRUST_STEPS. Keeps the gusts whose warning came in time.

    The others teach nothing, because then no policy is asked. The test still counts them.
    Returns (inputs, errors, how long each gust lasted). No policy is told the last one.
    """
    flown = fly_all(gusts, ranges, [Always(t) for t in TRUST_STEPS])
    both = [(g, f) for g, f in zip(gusts, flown) if f['inputs']]
    return (np.array([f['inputs'] for _, f in both]), np.array([f['error_cm'] for _, f in both]),
            np.array([[g['gust_open_ms']] for g, _ in both]))


def gust_set(name, count, ranges):
    return [random_gust(ranges, FIRST_SEED[name] + n) for n in range(count)]


# ---------- Comparing ----------

def better_by(old, new, seed=0):
    """How many percent smaller the new average error is, with its 95 percent range.

    Redraws whole gusts, keeping each gust's two errors together.
    """
    old, new = np.asarray(old), np.asarray(new)
    pick = np.random.default_rng(seed).integers(0, len(old), (RESAMPLES, len(old)))
    redrawn = 100 * (1 - new[pick].mean(axis=1) / old[pick].mean(axis=1))
    return (100 * (1 - new.mean() / old.mean()), *np.percentile(redrawn, [2.5, 97.5]))


def verdict(low, high):
    if low > 0:
        return 'learned is better'
    return 'learned is WORSE' if high < 0 else 'no clear difference'


def show(change):
    return '%+.1f%% (%+.1f to %+.1f), %s' % (*change, verdict(*change[1:]))


def make(ranges, counts, say=print):
    """Steps 1 to 3. Returns (every policy by name, notes about the training, told_length).

    told_length is a second network that is also told how long the gust lasts. The warning
    doesn't say that, so it isn't a real policy. It shows if that is what the model is missing.
    """
    *training, lasted = fly_grid(gust_set('training', counts['training'], ranges), ranges)
    *validation, val_lasted = fly_grid(gust_set('validation', counts['validation'], ranges), ranges)
    # The plan tunes the gain on G-med only, with no added delay, and then freezes it
    tuning = fly_grid([plan_gust(ranges, FIRST_SEED['tuning'] + n, 'G-med', 0)
                       for n in range(counts['tuning'])], ranges)
    tries = [train_net(training, validation, seed) for seed in range(STARTS)]
    learned, _ = min(tries, key=lambda t: t[1])
    told_length, _ = min((train_net((np.hstack([training[0], lasted]), training[1]),
                                    (np.hstack([validation[0], val_lasted]), validation[1]), seed)
                          for seed in range(STARTS)), key=lambda t: t[1])
    policies = {'no warning': Always(0.0), 'fixed, as in the plan': Always(best_fixed(tuning[1])),
                'fixed, best on training': Always(best_fixed(training[1])),
                'if-then rule': best_if_then(*training), 'learned': learned}
    notes = {'warned_in_time': {'training': len(training[0]), 'validation': len(validation[0])},
             'validation_error_of_each_start_cm': [float(error) for _, error in tries],
             'numbers_in_the_network': learned.net.count(),
             'fixed, as in the plan': policies['fixed, as in the plan'].trust,
             'fixed, best on training': policies['fixed, best on training'].trust,
             'if-then rule': str(policies['if-then rule'])}
    say('Trained on %d gusts, checked on %d. The network has %d numbers.' % (
        len(training[0]), len(validation[0]), learned.net.count()))
    say('Fixed trust, tuned on G-med like in the plan: %.2f' % notes['fixed, as in the plan'])
    say('Fixed trust, best on the training gusts:      %.2f' % notes['fixed, best on training'])
    say('If-then rule: ' + notes['if-then rule'])
    say('Validation error from %d random starts: %s cm' % (STARTS, ', '.join(
        '%.3f' % error for _, error in tries)))
    return policies, notes, told_length


def test(policies, gusts, ranges, moves=False, told_length=None):
    """Fly gusts nobody has trained on. Returns {name: error of each gust in cm}."""
    flown = fly_all(gusts, ranges,
                    list(policies.values()) + [Always(t) for t in TRUST_STEPS], moves)
    errors = np.array([f['error_cm'] for f in flown])
    found = {name: errors[:, n] for n, name in enumerate(policies)}
    # Nobody could really do this. It shows how much there is to gain at all
    found['perfect hindsight'] = errors.min(axis=1)
    found['in_time'] = np.array([f['inputs'] is not None for f in flown])
    if told_length:
        trust = [told_length([*f['inputs'], g['gust_open_ms']]) if f['inputs'] else 0.0
                 for f, g in zip(flown, gusts)]
        found['learned, if told the length'] = error_at(errors[:, len(policies):], trust)
    return found


def compare(policies, ranges, counts, told_length=None, say=print):
    """Step 4. Returns (the test set, the plan's gusts by type and delay, the lines of the report)."""
    rows = []

    def report(name, found):
        for other in ('fixed, as in the plan', 'fixed, best on training', 'if-then rule'):
            change = better_by(found[other], found['learned'])
            rows.append([name, len(found['learned']), other, *change, verdict(*change[1:])])
            say('  %-38s against %-24s %s' % (name, other, show(change)))

    held_out = test(policies, gust_set('test', counts['test'], ranges), ranges,
                    told_length=told_length)
    say('\nTEST SET: %d gusts it never saw. In %d of them the warning came in time.' % (
        len(held_out['in_time']), held_out['in_time'].sum()))
    for name, errors in held_out.items():
        if name != 'in_time':
            say('  %-26s %.3f cm average error' % (name, errors.mean()))
    say('\nHow much smaller the learned model\'s error is, with the 95% range:')
    report('random gusts', held_out)
    if told_length:
        say('  If it were told how long the gust lasts: %+.1f%% (%+.1f to %+.1f) against the best '
            'fixed trust' % better_by(held_out['fixed, best on training'],
                                      held_out['learned, if told the length']))

    cells = list(itertools.product(MAIN_GUSTS, DELAYS))
    gusts = [plan_gust(ranges, FIRST_SEED['plan'] + n, gust, delay)
             for n, (gust, delay, _) in enumerate(
                 (*cell, n) for cell in cells for n in range(counts['plan']))]
    flown = test(policies, gusts, ranges)
    plan = {cell: {name: errors[i * counts['plan']:(i + 1) * counts['plan']]
                   for name, errors in flown.items()} for i, cell in enumerate(cells)}
    for gust in MAIN_GUSTS:
        report(gust + ', all delays', {name: np.concatenate(
            [plan[gust, delay][name] for delay in DELAYS]) for name in flown})

    say('\nWhat if our ranges are wrong, or the drones fly a path?')
    first = FIRST_SEED['wrong']
    for n, (name, change) in enumerate(WRONG_GUESSES.items()):
        other = {key: r | dict(zip(('low', 'high'), change.get(key, (r['low'], r['high']))))
                 for key, r in ranges.items()}
        gusts = [random_gust(other, first + 10_000 * n + i) for i in range(counts['wrong'])]
        report(name, test(policies, gusts, other))
    gusts = [random_gust(ranges, first + 90_000 + i) for i in range(counts['wrong'])]
    report('both drones fly the line', test(policies, gusts, ranges, moves=True))
    return held_out, plan, rows


def draw(policies, held_out, plan, file, placeholder):
    """What it learned, how it did on the test set, and how it did on the plan's own gusts."""
    import matplotlib
    matplotlib.use('Agg')          # draw to a file, no window
    import matplotlib.pyplot as plt
    ink, quiet = '#1a1a1a', '#666666'
    color = {'no warning': '#b5b5b5', 'fixed, as in the plan': '#257de0',
             'fixed, best on training': '#7db4f0', 'if-then rule': '#8a63d2',
             'learned': '#f47230', 'learned, if told the length': '#f9c3a5',
             'perfect hindsight': '#dcdcdc'}
    figure, (one, two, three) = plt.subplots(1, 3, figsize=(16, 5.2))

    left = np.linspace(20, 600, 100)
    for strength, shade in ((1.0, 0.35), (1.5, 0.6), (2.0, 1.0)):
        trust = policies['learned'].many([(ms, strength, 1.5) for ms in left])
        one.plot(left, trust, color=color['learned'], alpha=shade, lw=2.5)
        one.annotate('%.1f m/s' % strength, (left[-1], trust[-1]), (4, -3 if strength > 1 else 3),
                     textcoords='offset points', color=ink, fontsize=9)
    fixed = policies['fixed, as in the plan'].trust
    one.plot([20, 600], [fixed, fixed], color=color['fixed, as in the plan'], lw=2, ls='--')
    one.annotate('fixed trust gain', (20, fixed), (0, -14), textcoords='offset points',
                 color=color['fixed, as in the plan'])
    one.set_ylim(0, MOST_TRUST)
    one.margins(x=0.12)
    one.set_title('What it learned (drones 1.50 m apart)', loc='left', color=ink)
    one.set_xlabel('time left before the gust (ms)', color=quiet)
    one.set_ylabel('trust in a warning of this strength', color=quiet)

    names = list(color)
    bars = two.barh(names[::-1], [held_out[n].mean() for n in names[::-1]], 0.62,
                    color=[color[n] for n in names[::-1]])
    two.bar_label(bars, fmt='%.2f', color=ink, padding=3)
    two.set_title('Test set: average error (cm)', loc='left', color=ink)
    two.margins(x=0.14)

    shown = ('no warning', 'fixed, as in the plan', 'fixed, best on training', 'learned')
    for n, name in enumerate(shown):
        tall = [np.mean([plan[gust, delay][name].mean() for delay in DELAYS])
                for gust in MAIN_GUSTS]
        bars = three.bar([i + (n - 1.5) * 0.21 for i in range(len(MAIN_GUSTS))], tall, 0.19,
                         color=color[name], label=name)
        three.bar_label(bars, fmt='%.2f', color=ink, fontsize=8, padding=2)
    three.set_xticks(range(len(MAIN_GUSTS)), MAIN_GUSTS)
    three.set_title("The plan's gusts, all delays: average error (cm)", loc='left', color=ink)
    three.legend(frameon=False, loc='upper right')
    three.margins(y=0.15)
    for ax in (one, two, three):
        ax.spines[['top', 'right']].set_visible(False)
        ax.tick_params(colors=quiet, labelcolor=ink)
    figure.suptitle('SIMULATED. ' + ('PLACEHOLDER numbers from guessed wind and motion, not a '
                                     'result' if placeholder else 'Uses measured ranges'),
                    x=0.01, ha='left', weight='bold', color=ink)
    figure.tight_layout()
    figure.savefig(file, dpi=160, facecolor='white')
    plt.close(figure)


def save(folder, ranges, policies, notes, held_out, rows):
    """The model, the report and every test gust. Never written over an older one."""
    os.makedirs(folder, exist_ok=True)
    number = 1
    while os.path.exists(os.path.join(folder, 'SIM-trust-%d.json' % number)):
        number += 1
    start = os.path.join(folder, 'SIM-trust-%d' % number)
    with open(start + '.json', 'w') as f:
        json.dump({'what': 'trust model', 'simulated': True,
                   'placeholder': bool(still_guessed(ranges)),
                   'still_guessed': still_guessed(ranges), 'notes': notes,
                   'model': policies['learned'].to_dict(), 'ranges': ranges}, f, indent=1)
    with open(start + '-report.csv', 'w', newline='') as f:
        csv.writer(f).writerows([['gusts', 'how_many', 'learned_against', 'percent_smaller',
                                  'low', 'high', 'verdict'], *rows])
    with open(start + '-test-gusts.csv', 'w', newline='') as f:
        csv.writer(f).writerows([list(held_out), *zip(*held_out.values())])
    return start


def main(words=None):
    parser = argparse.ArgumentParser(description='Train and test the trust model in simulation.')
    parser.add_argument('--gusts', type=int, default=800,
                        help='training gusts. The other sets shrink and grow with it')
    parser.add_argument('--ranges', help='another file like sim/trust_ranges.toml')
    parser.add_argument('--out', default=os.path.join('sim_runs', 'trust'))
    args = parser.parse_args(words)
    ranges = load_ranges(args.ranges) if args.ranges else load_ranges()
    guessed = still_guessed(ranges)
    say = print
    say('SIMULATED. ' + ('PLACEHOLDER NUMBERS, NOT A RESULT. Still guessed: ' + ', '.join(guessed)
                         if guessed else 'All ranges are measured or from the plan.'))
    counts = {'training': args.gusts, 'validation': args.gusts // 3, 'test': args.gusts // 2,
              'tuning': max(8, args.gusts // 20), 'plan': max(2, args.gusts // 100),
              'wrong': max(8, args.gusts // 8)}
    policies, notes, told_length = make(ranges, counts)
    held_out, plan, rows = compare(policies, ranges, counts, told_length)
    start = save(args.out, ranges, policies, notes, held_out, rows)
    draw(policies, held_out, plan, start + '.png', bool(guessed))
    say('\nSaved %s.json, the report, the test gusts and a picture next to it.' % start)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
