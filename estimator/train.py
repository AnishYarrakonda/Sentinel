"""Fits both wind estimates to recorded G-med scout flights.

It also fits a plain straight line to the network's 150 inputs. That one is only
for comparison: if the network can't beat it, the network isn't worth its
numbers. It never goes on a drone.

    python -m estimator.train fitted/wind-v1.json RUN_FOLDER RUN_FOLDER ...

The plan wants 30 flights: 20 to train on, 5 to check on while choosing, and 5
that nobody looks at until everything is frozen. This prints only the names of
those last 5. After the freeze, open them once:

    python -m estimator.train fitted/wind-v1.json RUN_FOLDER ... --final-test
"""

import argparse
import datetime
import json
import os

import numpy as np

from estimator.recordings import load_recordings, split_by_flight
from estimator.small_net import SmallNet, squared_error_slope
from estimator.wind import (FULL_MOTOR, INPUTS, network_wind, physics_wind, ready_to_use,
                            sideways_push_g)
from shared.settings import load


def table(settings, recordings):
    """Every usable moment: its last 10 readings, and the wind sensor's answer."""
    get = settings.get
    step_ms = 1000 / get('estimator.rate_hz')
    length = round(get('estimator.history_ms') / step_ms)
    histories, winds = [], []
    for rec in recordings:
        if rec.wind is None:
            raise SystemExit('STOPPED: %s has no wind sensor readings.' % rec.run)
        if np.diff(rec.time_ms).max() > get('estimator.max_gap_ms'):
            continue                   # the plan leaves out gusts where readings stopped
        readings = np.stack([rec.columns[name] for name in INPUTS], axis=1)
        if np.isnan(readings).any():
            raise SystemExit('STOPPED: %s has empty boxes in columns the estimate needs.' % rec.run)
        use = rec.part(rec.zero_ms - 1000 * get('analysis.before_gust_s'),
                       rec.zero_ms + 1000 * get('analysis.window_s'))
        for i in np.flatnonzero(use):
            first = i - length + 1
            if first >= 0 and rec.time_ms[i] - rec.time_ms[first] < length * step_ms:
                histories.append(readings[first:i + 1].ravel())
                winds.append(rec.wind[i])
    if not histories:
        raise SystemExit('STOPPED: no usable readings.')
    return np.array(histories), np.array(winds)


def fit_physics(readings, winds):
    """Find the two numbers in the physics formula that fit best (least squares)."""
    x = dict(zip(INPUTS, readings.T))
    push = sideways_push_g(x['roll_deg'], x['pitch_deg'], x['yaw_deg'], x['acc_x_g'], x['acc_y_g'])
    motor = (x['motor1'] + x['motor2'] + x['motor3'] + x['motor4']) / (4 * FULL_MOTOR)
    known = np.stack([motor * (winds - x['vx_m_s']), np.ones(len(winds))], axis=1)
    (drag, error), *_ = np.linalg.lstsq(known, push, rcond=None)
    if not drag > 0:
        raise SystemExit('STOPPED: the drag number came out as %g. It has to be above 0, so check '
                         'the signs of the lean, the accelerometer and the wind sensor.' % drag)
    return {'drag': float(drag), 'error_g': float(error)}


def fit_straight_line(x, winds, check_x, check_winds):
    """One number per input, and the wind is the sum. For comparison only.

    Holding back keeps the numbers small, so it doesn't learn noise. The checking
    flights pick how much, the same flights that tell the network when to stop.
    """
    middle = winds.mean()
    square, cross = x.T @ x / len(x), x.T @ (winds - middle) / len(x)
    best = {'error': np.inf}
    for hold_back in 10.0 ** np.arange(-4, 2):
        numbers = np.linalg.solve(square + hold_back * np.eye(len(square)), cross)
        error = float(np.mean((check_x @ numbers + middle - check_winds) ** 2))
        if error < best['error']:
            best = {'error': error, 'numbers': numbers.tolist(), 'hold_back': float(hold_back)}
    return {'numbers': best['numbers'], 'hold_back': best['hold_back']}


def errors(settings, fitted, histories, winds):
    """Typical error of each way in m/s (root mean square)."""
    ready, last = ready_to_use(fitted), settings.get('estimator.average_readings')
    per_reading = histories.reshape(len(histories), -1, len(INPUTS))[:, -last:]
    physics = np.mean([physics_wind(ready['physics'], per_reading[:, i])
                       for i in range(last)], axis=0)
    straight = ((histories - ready['input_middle']) / ready['input_spread']
                @ np.array(ready['straight_line']['numbers']) + ready['wind_middle'])
    def typical(guess):
        return float(np.sqrt(np.mean((guess - winds) ** 2)))
    return {'physics_m_s': typical(physics), 'network_m_s': typical(network_wind(ready, histories)),
            'straight_line_m_s': typical(straight),
            'always_guessing_the_average_m_s': typical(np.full(len(winds), winds.mean()))}


def split(settings, folders, seed):
    counts = [settings.get('estimator.%s_flights' % k) for k in ('training', 'checking', 'final_test')]
    return split_by_flight(load_recordings(folders, 'scout', allowed=('G-med',)), counts, seed)


def train(settings, folders, rounds=60, patience=8, seed=0):
    training, checking, final = split(settings, folders, seed)
    histories, winds = table(settings, training)
    check_histories, check_winds = table(settings, checking)
    middle, spread = histories.mean(axis=0), histories.std(axis=0)
    spread = np.where(spread > 1e-6, spread, 1.0)      # a reading that never changes teaches nothing
    wind_middle, wind_spread = float(winds.mean()), float(winds.std())
    net = SmallNet([histories.shape[1], *settings.get('estimator.hidden_sizes'), 1],
                   ['relu'] * len(settings.get('estimator.hidden_sizes')) + ['none'], seed)

    # Stop when the checking flights stop getting better, and keep the best one.
    best = {'error': np.inf, 'net': None, 'round': 0}
    def after_round(number):
        guess = net.run((check_histories - middle) / spread)[:, 0] * wind_spread + wind_middle
        error = float(np.mean((guess - check_winds) ** 2))
        if error < best['error']:
            best.update(error=error, net=net.copy(), round=number)
        return number - best['round'] >= patience
    net.train((histories - middle) / spread, ((winds - wind_middle) / wind_spread)[:, None],
              squared_error_slope, rounds, seed=seed, after_round=after_round)

    straight = fit_straight_line((histories - middle) / spread, winds,
                                 (check_histories - middle) / spread, check_winds)
    margin = 0.1 * (winds.max() - winds.min())
    fitted = {
        'what': 'wind estimate', 'made_on': datetime.date.today().isoformat(), 'split_seed': seed,
        'simulated': any(r.simulated for r in training),
        'flights': {name: sorted({r.flight for r in group}) for name, group in
                    (('training', training), ('checking', checking), ('final_test', final))},
        'inputs': INPUTS,
        'physics': fit_physics(histories[:, -len(INPUTS):], winds),
        'straight_line': straight,
        'net': best['net'].to_dict(), 'network_numbers': best['net'].count(),
        'input_middle': middle.tolist(), 'input_spread': spread.tolist(),
        'wind_middle': wind_middle, 'wind_spread': wind_spread,
        'lowest_wind': float(winds.min() - margin), 'highest_wind': float(winds.max() + margin)}
    fitted['checking_error'] = errors(settings, fitted, check_histories, check_winds)
    return fitted


def final_test(settings, fitted, folders):
    """The one look at the 5 flights nobody has seen."""
    _, _, final = split(settings, folders, fitted['split_seed'])
    if sorted({r.flight for r in final}) != fitted['flights']['final_test']:
        raise SystemExit('STOPPED: these are not the flights this file was made with.')
    return errors(settings, fitted, *table(settings, final))


def save_new(file, fitted):
    """Refuses to write over an older file."""
    os.makedirs(os.path.dirname(file) or '.', exist_ok=True)
    with open(file, 'x') as f:
        json.dump(fitted, f, indent=1)


def show(name, result):
    print('%s: physics %.3f m/s, network %.3f m/s, straight line (only to compare) %.3f m/s, '
          'always guessing the average %.3f m/s' % (
        name, result['physics_m_s'], result['network_m_s'], result['straight_line_m_s'],
        result['always_guessing_the_average_m_s']))


def main(words=None):
    parser = argparse.ArgumentParser(description='Fit the wind estimates to G-med scout flights.')
    parser.add_argument('file', help='where to save the result')
    parser.add_argument('folders', nargs='+', help='log folders of the G-med scout flights')
    parser.add_argument('--final-test', action='store_true',
                        help='only after the freeze: test once on the flights set aside')
    args = parser.parse_args(words)
    settings = load()
    if args.final_test:
        with open(args.file) as f:
            fitted = json.load(f)
        result = final_test(settings, fitted, args.folders)
        save_new(args.file.replace('.json', '') + '-final-test.json', result)
        show('Typical error on the flights set aside', result)
    else:
        fitted = train(settings, args.folders)
        save_new(args.file, fitted)
        show('Typical error on the checking flights', fitted['checking_error'])
        print('Set aside until the freeze: ' + ', '.join(fitted['flights']['final_test']))
    if fitted['simulated']:
        print('SIMULATED DATA. This tests the code. It is not a result.')


if __name__ == '__main__':
    main()
