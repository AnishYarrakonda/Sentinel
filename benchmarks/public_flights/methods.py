"""The ways of working out the wind that we compare.

average     Always answers the average wind it trained on. Anything useful beats it.
formula     Our physics formula, exactly as in estimator/wind.py.
tuned       The same physics with every reasonable choice tried, and the best one
            kept. The network gets to tune itself, so the formula should too.
straight    A straight-line fit on the same inputs as the network. If it does as
            well, the network's curves aren't what helps.
network     Our small network, same code and same hidden layers as the scout's.

Every method fits on the training flights and makes its choices on the checking
flights. None of them sees a test flight.
"""

import itertools

import numpy as np

from estimator.small_net import SmallNet, squared_error_slope
from estimator.train import fit_physics
from estimator.wind import FULL_MOTOR, INPUTS, physics_wind, sideways_push_g


def windows(flight, length):
    """Each row: `length` readings in a row, oldest first."""
    r = flight.readings
    rows = np.stack([r[i:len(r) - length + 1 + i] for i in range(length)], axis=1).reshape(
        len(r) - length + 1, -1)
    return rows if flight.keep is None else rows[flight.keep[length - 1:]]


def true_wind(flight, length):
    """The true wind at the last reading of each window."""
    wind = np.broadcast_to(flight.wind, len(flight.readings))[length - 1:]
    return wind if flight.keep is None else wind[flight.keep[length - 1:]]


def table(flights, length):
    return (np.concatenate([windows(f, length) for f in flights]),
            np.concatenate([true_wind(f, length) for f in flights]))


def typical(guess, wind):
    """Typical error, in m/s (root mean square)."""
    return float(np.sqrt(np.mean((guess - wind) ** 2)))


def flight_error(guess_from, flights, length):
    """Typical error of each flight, then the average, so a long flight counts once."""
    return float(np.mean([typical(guess_from(windows(f, length)), true_wind(f, length))
                          for f in flights]))


def last_readings(inputs, count):
    return inputs.reshape(len(inputs), -1, len(INPUTS))[:, -count:]


def averaged(one_reading_wind, inputs, count):
    return np.mean([one_reading_wind(r) for r in last_readings(inputs, count).swapaxes(0, 1)], axis=0)


def fit_average(training, checking, length, seed):
    middle = np.mean([np.mean(f.wind) for f in training])
    return lambda inputs: np.full(len(inputs), middle), {}


def fit_formula(training, checking, length, seed):
    inputs, winds = table(training, length)
    physics = fit_physics(inputs[:, -len(INPUTS):], winds)
    count = min(5, length)             # estimator.average_readings
    return lambda x: averaged(lambda r: physics_wind(physics, r), x, count), physics


def formula_parts(readings, motor_power, curved, turned=False):
    """wind - drone's speed = these columns x fitted numbers."""
    x = dict(zip(INPUTS, readings.T))
    push = sideways_push_g(x['roll_deg'], x['pitch_deg'], x['yaw_deg'], x['acc_x_g'], x['acc_y_g'])
    motor = (x['motor1'] + x['motor2'] + x['motor3'] + x['motor4']) / (4 * FULL_MOTOR)
    push = push / motor ** motor_power
    parts = [push, np.ones(len(push))]
    if curved:                         # drag that grows faster than the wind does
        parts.append(np.sign(push) * np.sqrt(np.abs(push)))
    if turned:                         # the wind sensor isn't lined up with the drone
        side = sideways_push_g(x['roll_deg'], x['pitch_deg'], x['yaw_deg'] - 90, x['acc_x_g'], x['acc_y_g'])
        parts.append(side / motor ** motor_power)
    return np.stack(parts, axis=1), x['vx_m_s']


def fit_tuned(training, checking, length, seed, turned_options=(False,)):
    """Fits the wind itself, not the push, because the wind is what gets scored."""
    inputs, winds = table(training, length)
    plain, numbers = fit_formula(training, checking, length, seed)
    best = (flight_error(plain, checking, length), plain, {'kind': 'as planned'} | numbers)
    counts = sorted({1, (length + 1) // 2, length})
    for power, curved, count, turned in itertools.product((0, 1, 2), (False, True), counts, turned_options):
        def smooth(x):                 # calm the readings first, then use the formula
            return last_readings(x, count).mean(axis=1)
        parts, speed = formula_parts(smooth(inputs), power, curved, turned)
        fitted, *_ = np.linalg.lstsq(parts, winds - speed, rcond=None)
        def guess(x, power=power, curved=curved, fitted=fitted, count=count, turned=turned):
            parts, speed = formula_parts(last_readings(x, count).mean(axis=1), power, curved, turned)
            return parts @ fitted + speed
        error = flight_error(guess, checking, length)
        if error < best[0]:
            best = (error, guess, {'kind': 'refitted', 'motor_power': power, 'curved': curved,
                                   'readings': count, 'turned': turned, 'numbers': fitted.tolist()})
    return best[1], best[2]


def scaler(inputs):
    middle, spread = inputs.mean(axis=0), inputs.std(axis=0)
    spread = np.where(spread > 1e-6, spread, 1.0)
    return lambda x: (x - middle) / spread


def fit_straight(training, checking, length, seed):
    inputs, winds = table(training, length)
    scale, middle = scaler(inputs), winds.mean()
    x = scale(inputs)
    square, cross = x.T @ x, x.T @ (winds - middle)
    best = (np.inf, None, {})
    for hold_back in 10.0 ** np.arange(-4, 2):    # larger keeps the numbers smaller
        fitted = np.linalg.solve(square + hold_back * len(x) * np.eye(x.shape[1]), cross)
        guess = lambda raw, fitted=fitted: scale(raw) @ fitted + middle
        error = flight_error(guess, checking, length)
        if error < best[0]:
            best = (error, guess, {'hold_back': float(hold_back)})
    return best[1], best[2]


def fit_network(training, checking, length, seed, hidden=(56, 28), rounds=60, patience=8):
    """The same steps as estimator/train.py."""
    inputs, winds = table(training, length)
    scale, middle, spread = scaler(inputs), winds.mean(), winds.std()
    net = SmallNet([inputs.shape[1], *hidden, 1], ['relu'] * len(hidden) + ['none'], seed)
    def answer(used, x):
        return used.run(scale(x))[:, 0] * spread + middle
    best = {'error': np.inf, 'net': None, 'round': 0}
    def after_round(number):
        error = flight_error(lambda x: answer(net, x), checking, length)
        if error < best['error']:
            best.update(error=error, net=net.copy(), round=number)
        return number - best['round'] >= patience
    net.train(scale(inputs), ((winds - middle) / spread)[:, None], squared_error_slope, rounds,
              seed=seed, after_round=after_round)
    return lambda x: answer(best['net'], x), {'round': best['round'], 'numbers': net.count()}


METHODS = {'average': fit_average, 'formula': fit_formula, 'tuned': fit_tuned,
           'straight': fit_straight, 'network': fit_network}
