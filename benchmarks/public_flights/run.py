"""Compares our wind network with our physics formula on other people's flights.

    git clone https://github.com/aerorobotics/neural-fly OUTSIDE_THIS_REPO
    python -m benchmarks.public_flights.run OUTSIDE_THIS_REPO/neural-fly

A side check on public data. NOT our experiment, and not part of our plan.
The tests, the scores and the main question below were written down and committed
before the first run.

MAIN QUESTION: for a wind strength that was never in training, is the network's
typical error smaller than the tuned formula's? Score: test 'new_wind', 100 ms of
readings, the wind strengths between the smallest and the largest (beyond those
ends nothing in training shows what to expect, so they are shown but not counted).

new_wind    Leave out every flight at one wind strength, for each strength in turn.
new_flight  Leave out every flight of one controller. The same wind strengths are
            still in training, so a method could pass by recognizing them.
new_path    Train on random paths only, test on figure eights.
other_drone new_wind again, on the Intel drone. Its 100 readings a second match
            ours, so this is the exact 10,081 number network.
swinging    Train on all the steady flights, then watch the wind swing.
"""

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from benchmarks.public_flights.methods import METHODS, typical, windows
from benchmarks.public_flights.neural_fly import load

SEEDS = range(5)
SWING_RAD_S = 1.0                      # the authors' sin(t)


def pick(options, seed):
    return options[int(np.random.default_rng(seed).integers(len(options)))]


def leave_out(flights, key, seed):
    """Every split that tests on one group, with another group to make choices on."""
    groups = sorted({key(f) for f in flights})
    for group in groups:
        check = pick([g for g in groups if g != group], [seed, groups.index(group)])
        yield (str(group), [f for f in flights if key(f) not in (group, check)],
               [f for f in flights if key(f) == check], [f for f in flights if key(f) == group])


def splits(flights, seed):
    """(test, group, training flights, checking flights, test flights)"""
    custom = [f for f in flights if f.vehicle == 'custom' and f.wind is not None]
    eights = [f for f in custom if f.path == 'figure8']
    random = [f for f in custom if f.path == 'random3']
    intel = [f for f in flights if f.vehicle == 'intel']
    for test, which, key in (('new_wind', custom, lambda f: f.wind),
                             ('new_flight', eights, lambda f: f.controller),
                             ('other_drone', intel, lambda f: f.wind)):
        for split in leave_out(which, key, seed):
            yield (test, *split)
    within = max(f.wind for f in random)
    check = pick(random, [seed, 99])
    yield ('new_path', 'figure8', [f for f in random if f is not check], [check],
           [f for f in eights if f.wind <= within])
    check = pick(sorted({f.controller for f in eights}), [seed, 98])
    yield ('swinging', 'swinging', [f for f in custom if f.path != 'figure8' or f.controller != check],
           [f for f in eights if f.controller == check],
           [f for f in flights if f.wind is None])


def swing(guess, rate_hz):
    """The middle, the size of the swing, and the leftover jitter of an answer over time."""
    t = np.arange(len(guess)) / rate_hz * SWING_RAD_S
    parts = np.stack([np.ones(len(t)), np.sin(t), np.cos(t)], axis=1)
    fitted, *_ = np.linalg.lstsq(parts, guess, rcond=None)
    return {'middle': float(fitted[0]), 'swing': float(np.hypot(*fitted[1:])),
            'start': float(np.arctan2(fitted[2], fitted[1])),
            'leftover': float(np.std(guess - parts @ fitted))}


def run_split(job):
    (test, group, training, checking, tested), seed, history_ms = job
    names = [{f.name for f in part} for part in (training, checking, tested)]
    if names[0] & names[1] or names[0] & names[2] or names[1] & names[2]:
        raise SystemExit('STOPPED: a flight is in two groups.')
    length = round(history_ms * tested[0].rate_hz / 1000)
    rows = []
    for method, fit in METHODS.items():
        answer, _ = fit(training, checking, length, seed)
        for f in tested:
            guess = answer(windows(f, length))
            score = (swing(guess, f.rate_hz) if f.wind is None else
                     {'error': typical(guess, f.wind), 'bias': float(np.mean(guess) - f.wind),
                      'jitter': float(np.std(guess))})
            rows.append({'test': test, 'group': group, 'seed': seed, 'history_ms': history_ms,
                         'method': method, 'flight': f.name, 'wind': f.wind} | score)
    return rows


def middle_winds(rows):
    """Leaves out the smallest and the largest wind."""
    winds = {r['wind'] for r in rows}
    return [r for r in rows if min(winds) < r['wind'] < max(winds)]


def group_errors(rows, method):
    """One typical error for each group: average the seeds, then the flights."""
    groups = sorted({r['group'] for r in rows})
    def one(group):
        mine = [r for r in rows if r['group'] == group and r['method'] == method]
        return np.mean([np.mean([r['error'] for r in mine if r['flight'] == flight])
                        for flight in sorted({r['flight'] for r in mine})])
    return groups, np.array([one(g) for g in groups])


def compare(rows, first='network', second='tuned', draws=10000):
    """first minus second, redrawing whole groups, because flights in a group aren't independent."""
    groups, a = group_errors(rows, first)
    _, b = group_errors(rows, second)
    gap = a - b
    redrawn = gap[np.random.default_rng(2027).integers(len(gap), size=(draws, len(gap)))].mean(axis=1)
    return {'groups': len(groups), 'difference': float(gap.mean()),
            'low': float(np.quantile(redrawn, 0.025)), 'high': float(np.quantile(redrawn, 0.975)),
            'groups_first_wins': int((gap < 0).sum())}


def summary(rows):
    out = {}
    for history_ms in sorted({r['history_ms'] for r in rows}):
        for test in ('new_wind', 'new_flight', 'new_path', 'other_drone'):
            mine = [r for r in rows if r['test'] == test and r['history_ms'] == history_ms]
            if test in ('new_wind', 'other_drone'):
                mine = middle_winds(mine)
            entry = {m: float(group_errors(mine, m)[1].mean()) for m in METHODS}
            if test != 'new_path':
                entry['network_minus_tuned'] = compare(mine)
                entry['network_minus_straight'] = compare(mine, second='straight')
            out['%s, %d ms' % (test, history_ms)] = entry
    return out


def save(file, result):
    """One row per line, rounded, so the file stays small."""
    tidy = [{k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()} for r in result['rows']]
    with open(file, 'w') as f:
        f.write('{"what": %s,\n"summary": %s,\n"rows": [\n%s\n]}\n' % (
            json.dumps(result['what']), json.dumps(result['summary'], indent=1),
            ',\n'.join(json.dumps(r) for r in tidy)))


def main(words=None):
    parser = argparse.ArgumentParser(description='Compare our wind estimates on public flights.')
    parser.add_argument('folder', help='a copy of github.com/aerorobotics/neural-fly')
    parser.add_argument('--save', default='benchmarks/public_flights/results.json')
    parser.add_argument('--seeds', type=int, default=len(SEEDS))
    args = parser.parse_args(words)
    flights = load(args.folder)
    jobs = [(split, seed, history_ms) for history_ms in (100, 200)
            for seed in range(args.seeds) for split in splits(flights, seed)]
    with ProcessPoolExecutor(os.cpu_count()) as pool:
        rows = [row for part in pool.map(run_split, jobs) for row in part]
    result = {'what': "Side check on other people's flights (Neural-Fly, doi:10.1126/scirobotics.abm6597)."
                      ' Not our data, not our experiment.', 'summary': summary(rows), 'rows': rows}
    save(args.save, result)
    for name, entry in result['summary'].items():
        print(name)
        for key, value in entry.items():
            print('   %-24s %s' % (key, value if isinstance(value, dict) else '%.3f m/s' % value))


if __name__ == '__main__':
    main()
