"""Tests the whole statistics part thousands of times, on pretend experiments with a known answer.

    python -m sim.stress_analysis all               every table, about 15 minutes
    python -m sim.stress_analysis honest --times 50  one table, quicker and rougher

PRETEND. Every number that goes in is made up, so nothing here is a result about drones. It only
says if our ANALYSIS can be trusted: does it stay quiet when nothing is there, does it find what
is there, and does its 95% range hold the true answer about 95% of the time?

One pretend experiment is a table of gusts like the one the analysis makes from raw logs. Raw logs
themselves are tested by `analysis.run_all demo` and tests/test_analysis.py.

The tables:
    honest    false alarms, and how often the range holds the truth, in good and bad situations
    power     how often a real benefit is found, by its size, the gust spread and the gust count
    crossing  how well "the delay where the scout stops helping" is found
    time      how many flights and hours the planned gusts take
"""

import argparse
import csv
import math
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from analysis.logs import wanted_conditions
from analysis.results import Analysis
from rig.pretend import sim_settings

LEARNING_IMPROVES = 0.15
BASE_CM = {'G-fast': 3.0, 'G-slow': 8.0, 'G-asym': 5.0}
# What is normal in a pretend experiment. Each situation below changes one or two of these.
NORMAL = dict(
    per_condition=80, per_flight=11,
    scout=0.20, reference=0.30,      # share of the no-warning error removed
    gust_spread=0.25, flight_spread=0.10, skewed=False,
    fade=0.0,                # how much worse the error is at the end of a flight, as a share
    drift=0.0,               # how much worse the last flight is than the first
    lap_spot=0.0,            # the benefit at the one spot used differs this much from the whole lap
    swapped=0.0,             # share of T1 and T2 gusts with each other's label
    twice=0.0,               # share of flights that are in the folder twice
    silent_loss=0.0,         # share of warnings that never arrived, without anyone noticing
    lost_above=None,         # gusts with more error than this many times their usual are thrown out
    shuffled=True)           # False: all gusts of one condition after each other


def truth(condition, how):
    """The planted average error in cm."""
    value = BASE_CM[condition.gust] * (1 - LEARNING_IMPROVES * (condition.controller == 'learning'))
    benefit = {'none': 0.0, 'scout': how['scout'], 'reference': how['reference']}[condition.warning]
    return value * (1 - benefit * (1 - condition.delay_ms / 450))


def experiment(settings, seed, kind='main', **changes):
    """One pretend experiment: a row for every gust that counts."""
    how, dice = NORMAL | changes, np.random.default_rng(seed)
    groups = wanted_conditions(settings)
    block = groups['main'] + (groups['delay sweep'] if kind == 'sweep' else [])
    order = []
    for number in range(how['per_condition']):
        order += [(number, block[i]) for i in dice.permutation(len(block))]
    if not how['shuffled']:
        order.sort(key=lambda g: g[1])
    size, rows = how['per_flight'], []
    flights = math.ceil(len(order) / size)
    spread = how['gust_spread']
    for f in range(flights):
        gusts, flight = order[f * size:(f + 1) * size], []
        flight_is = max(0.2, 1 + dice.normal(0, how['flight_spread']) + how['drift'] * f / flights)
        for place, (number, condition) in enumerate(gusts):
            warned = condition.warning != 'none'
            plan = dict(how)
            if warned and dice.random() < how['silent_loss']:
                plan |= {'scout': 0.0, 'reference': 0.0}
            elif warned:
                plan |= {w: how[w] + how['lap_spot'] for w in ('scout', 'reference')}
            while True:          # a thrown-out gust is flown again in the same condition
                if how['skewed']:
                    wide = math.sqrt(math.log(1 + spread ** 2))
                    luck = dice.lognormal(-wide ** 2 / 2, wide)
                else:
                    luck = max(0.2, 1 + dice.normal(0, spread))
                cm = (truth(condition, plan) * flight_is * luck
                      * (1 + how['fade'] * place / max(1, size - 1)))
                limit = how['lost_above']
                if limit is None or cm <= limit * BASE_CM[condition.gust]:
                    break
            label = condition
            if condition.controller == 'pid' and dice.random() < how['swapped']:
                label = condition._replace(warning={'none': 'scout', 'scout': 'none'}.get(
                    condition.warning, condition.warning))
            flight.append({'flight': 'F%04d' % f, 'condition': label, 'block': number,
                           'average_cm': cm})
        rows += flight
        if dice.random() < how['twice']:
            rows += [g | {'flight': g['flight'] + ' again'} for g in flight]
    return rows


def found(rows, settings):
    return {e.name: e for e in Analysis(rows, settings).main()}


SITUATIONS = {
    'normal': {},
    'every gust varies twice as much': dict(gust_spread=0.5, skewed=True),
    'flights differ a lot (25%)': dict(flight_spread=0.25),
    'battery fade: 30% worse by the end of a flight': dict(fade=0.3),
    'slow change: 40% worse by the last flight': dict(drift=0.4),
    'NOT shuffled, and a slow change': dict(drift=0.4, shuffled=False),
    '20% of flights are in the folder twice': dict(twice=0.2),
    '10% of T1 and T2 labels swapped': dict(swapped=0.10),
    '10% of warnings lost, nobody noticed': dict(silent_loss=0.10),
    'the hardest gusts get thrown out': dict(lost_above=1.3),
    'one lap spot, where a warning helps 10 points more': dict(lap_spot=0.10),
}


def one_honest(job):
    """(how far off, held the truth, called it an effect) for one experiment."""
    settings, name, effect, seed = job
    plan = {} if effect else dict(scout=0.0, reference=0.0)
    e = found(experiment(settings, seed, **(plan | SITUATIONS[name])), settings)[
        'scout_pid_percent']
    right = 100 * NORMAL['scout'] if effect else 0.0
    return e.value - right, e.low <= right <= e.high, e.low > 0 or e.high < 0


def one_peek(job):
    """Look after every 10 blocks and stop at the first clear effect. Nothing is really there."""
    settings, seed = job
    rows = experiment(settings, seed, scout=0.0, reference=0.0)
    for blocks in range(10, NORMAL['per_condition'] + 1, 10):
        e = found([r for r in rows if r['block'] < blocks], settings)['scout_pid_percent']
        if e.low > 0 or e.high < 0:
            return True
    return False


def honest(run, settings, times):
    rows = []
    for name in SITUATIONS:
        quiet, real = (np.array(run(one_honest, [(settings, name, effect, seed)
                                                 for seed in range(times)]), float)
                       for effect in (False, True))
        rows.append({'situation': name,
                     'false_alarms_percent': 100 * quiet[:, 2].mean(),
                     'range_holds_the_truth_percent': 100 * real[:, 1].mean(),
                     'usually_off_by_points': real[:, 0].mean()})
    peeks = run(one_peek, [(settings, seed) for seed in range(times)])
    return rows + [{'situation': 'looking every 10 blocks, stopping at the first clear effect',
                    'false_alarms_percent': 100 * np.mean(peeks),
                    'range_holds_the_truth_percent': np.nan, 'usually_off_by_points': np.nan}]


def one_power(job):
    settings, seed, changes = job
    a = Analysis(experiment(settings, seed, **changes), settings)
    main = {e.name: e for e in a.main()}
    one_type = {e.name: e for e in a.by_gust()}
    return [main['scout_pid_percent'].low > 0, one_type['scout_pid_G-fast_percent'].low > 0,
            np.isfinite(main['share_pid'].value),
            (main['share_pid'].high - main['share_pid'].low) / 2]


def power(run, settings, times):
    rows = []
    for spread in (0.25, 0.50):
        for gusts in (20, 40, 60, 80):
            for benefit in (0.05, 0.10, 0.15, 0.20):
                changes = dict(scout=benefit, reference=1.5 * benefit, gust_spread=spread,
                               skewed=True, per_condition=gusts)
                many = np.array(run(one_power, [(settings, seed, changes)
                                                for seed in range(times)]), float)
                rows.append({'gust_spread_percent': 100 * spread, 'gusts_per_condition': gusts,
                             'real_benefit_percent': 100 * benefit,
                             'found_all_three_gust_types_percent': 100 * many[:, 0].mean(),
                             'found_one_gust_type_percent': 100 * many[:, 1].mean(),
                             'share_worked_out_percent': 100 * many[:, 2].mean(),
                             'share_plus_or_minus_points': float(np.nanmedian(many[:, 3]))
                             if many[:, 2].any() else np.nan})
    return rows


def one_crossing(job):
    settings, seed, changes = job
    a = Analysis(experiment(settings, seed, 'sweep', **changes), settings)
    return [[c['crossing_ms'], c['low_ms'], c['high_ms']] for c in a.crossing()]


def crossing(run, settings, times):
    """The true crossing is always at 450 ms."""
    rows = []
    for spread in (0.25, 0.50):
        for benefit in (0.10, 0.20, 0.30):
            many = np.array(run(one_crossing, [
                (settings, seed, dict(scout=benefit, gust_spread=spread, skewed=True))
                for seed in range(times)]), float)
            for i, method in enumerate(('october', 'line')):
                value, low, high = many[:, i].T
                known = np.isfinite(value)
                rows.append({'gust_spread_percent': 100 * spread,
                             'benefit_at_0_ms_percent': 100 * benefit, 'method': method,
                             'gave_an_answer_percent': 100 * known.mean(),
                             'middle_answer_ms': np.median(value[known]) if known.any() else np.nan,
                             'within_150_ms_percent': 100 * (abs(value - 450) <= 150).mean(),
                             'range_holds_450_percent': 100 * np.mean(
                                 (low <= 450) & (high >= 450))})
    return rows


def flight_time(gusts, thrown_out, gusts_per_flight, flight_min, between_min):
    """(tries, flights, hours in the air, hours in the room)."""
    tries = gusts / (1 - thrown_out)
    flights = math.ceil(tries / gusts_per_flight)
    return round(tries), flights, flights * flight_min / 60, flights * (
        flight_min + between_min) / 60


def time_needed(run, settings, times):
    """gusts_per_flight: 11 came out of pretend flights of 4 minutes. The rest are guesses."""
    need = settings.get('gusts_needed.per_condition')
    groups = {k: len(v) for k, v in wanted_conditions(settings).items()}
    main, sweep, near = groups['main'], groups['delay sweep'], groups['spacing test']
    choices = [('everything', main + sweep + near, need),
               ('without the spacing test', main + sweep, need),
               ('and without the 300 and 600 ms reference tests', main + sweep - 2, need)]
    choices += [('the same, %d gusts each' % n, main + sweep - 2, n) for n in (60, 40, 30, 20)]
    rows = []
    for name, conditions, each in choices:
        for thrown, per_flight, between in ((0.10, 11, 5), (0.15, 9, 8), (0.25, 7, 12)):
            tries, flights, air, room = flight_time(
                conditions * each, thrown, per_flight, settings.get('flight.max_flight_s') / 60,
                between)
            rows.append({'what': name, 'gusts': conditions * each,
                         'thrown_out_percent': 100 * thrown, 'gusts_per_flight': per_flight,
                         'minutes_between_flights': between, 'tries': tries, 'flights': flights,
                         'battery_charges': 2 * flights, 'hours_flying': air, 'hours_in_the_room': room})
    return rows


TABLES = {'honest': honest, 'power': power, 'crossing': crossing, 'time': time_needed}


def show(name, rows):
    print('\nPRETEND, %s' % name)
    print(' | '.join(rows[0]))
    for row in rows:
        print(' | '.join('%.3g' % v if isinstance(v, float) else str(v) for v in row.values()))


def main(words=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('what', choices=['all', *TABLES])
    parser.add_argument('--times', type=int, default=400, help='pretend experiments for each line')
    parser.add_argument('--out', default='sim_runs/stress', help='folder for the tables')
    args = parser.parse_args(words)
    settings = sim_settings({'analysis.resamples': 1000})
    os.makedirs(args.out, exist_ok=True)
    with ProcessPoolExecutor() as pool:
        def run(job, jobs):
            return list(pool.map(job, jobs, chunksize=8))
        for name in TABLES if args.what == 'all' else [args.what]:
            rows = TABLES[name](run, settings, args.times)
            show(name, rows)
            with open(os.path.join(args.out, 'PRETEND_%s.csv' % name), 'w', newline='') as f:
                writer = csv.DictWriter(f, ['simulated', *rows[0]])
                writer.writeheader()
                writer.writerows({'simulated': 1} | row for row in rows)


if __name__ == '__main__':
    main()
