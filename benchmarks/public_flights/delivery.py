"""The same comparison outdoors, on flights that carried a real wind sensor.

    python -m benchmarks.public_flights.delivery FOLDER_WITH_THE_FILES

The flights are Carnegie Mellon's package delivery drone (doi:10.1184/R1/12683453,
CC BY 4.0): an outdoor DJI Matrice 100 with an ultrasonic wind sensor on a pole.
NOT our data and NOT our experiment. FOLDER needs parameters.csv and the unzipped
flights/ folder from that page.

MAIN QUESTION, committed before its first run: on a day that was never in training,
is the network's typical error in the wind's STRENGTH smaller than the tuned
formula's? Only moments when the drone isn't moving sideways count (under 1 m/s),
like our scout. In most of them it is climbing or coming down. Score: average over
flights, then over days.

windy_days   Also shown: train on the calmer days, test on the four windiest.
hovering     Added AFTER seeing the main result: the same answers, scored only at
             moments when the drone isn't climbing or coming down either (under 0.5 m/s).

WHAT CHANGED, AND WHY. The first version (commit 5953974) scored the wind's
direction too, while cruising as well. We ran it once, with one repeat, and the
errors of 3 m/s looked wrong. Checking the files without any method showed:
- The wind sensor is about half a second late. Now corrected, for every method.
- Its direction can't be trusted. The worked-out wind swung by 2 to 5 m/s sideways
  when the drone turned, and no steady compass error explains it.
Its speed doesn't need the compass, and with the drone still, air speed is wind
speed. So that is what we score now. The first version's numbers don't count.

What we had to do to the readings:
- There is no motor reading. Battery power stands in for it: motor speed goes
  roughly with the cube root of power.
- There are about 7 readings a second, so 10 readings cover about 1.3 seconds,
  not 100 ms. The network is still our 10,081 numbers.
- Everything is turned to face where the drone faces.
"""

import argparse
import csv
import itertools
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from benchmarks.public_flights import methods
from benchmarks.public_flights.neural_fly import GRAVITY, Flight
from benchmarks.public_flights.run import compare, group_errors, save
from estimator.wind import FULL_MOTOR, INPUTS, sideways_push_g

LENGTH = 10
SEEDS = range(5)
FOLDS = 6
WINDY_DAYS = 4
SENSOR_LATE_S = 0.5
ON_THE_GROUND = ('A1', 'A2', 'A3')     # tests where it never took off
FLYING_ABOVE_M = 5
LARGEST_POWER_W = 1000                 # only sets the scale of the stand-in
LONGEST_GAP_S = 0.5
ALMOST_STILL_M_S = 1.0
LEVEL_M_S = 0.5
FEWEST_MOMENTS = 100
FEWEST_LEVEL = 30


def matrix(q):
    x, y, z, w = q.T
    return np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
                     2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
                     2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
                    axis=1).reshape(-1, 3, 3)


def readings_from(a):
    """Our 15 values, with x along the nose, y to the left and z up.

    Their drone has x right, y forward, z up. Their accelerometer and gyro have
    x forward, y right, z down.
    """
    to_ours = np.array([[0.0, 1, 0], [-1, 0, 0], [0, 0, 1]])
    flip = np.diag([1.0, -1, -1])
    R = matrix(a['orientation']) @ to_ours.T                   # room from forward, left, up
    roll, pitch = np.arctan2(R[:, 2, 1], R[:, 2, 2]), -np.arcsin(np.clip(R[:, 2, 0], -1, 1))
    power = np.clip(a['battery_voltage'] * a['battery_current'], 1, None)
    motor = np.cbrt(power / LARGEST_POWER_W) * FULL_MOTOR
    return np.column_stack([
        np.degrees(roll), np.degrees(pitch), np.zeros(len(roll)),
        np.degrees(a['angular'] @ flip), a['linear_acceleration'] @ flip / GRAVITY,
        np.repeat(motor[:, None], 4, axis=1), (a['velocity'] @ to_ours.T)[:, :2]])


def read_flight(folder, row):
    with open(os.path.join(folder, 'flights', row['flight'] + '.csv'), newline='') as f:
        rows = list(csv.DictReader(f))
    a = {k: np.array([float(r[k]) for r in rows]) for k in rows[0]}
    for name, parts in (('orientation', 'xyzw'), ('velocity', 'xyz'), ('angular', 'xyz'),
                        ('linear_acceleration', 'xyz')):
        a[name] = np.stack([a[name + '_' + p] for p in parts], axis=1)
    readings = readings_from(a)
    when = a['time'] + SENSOR_LATE_S                           # what the sensor says later is about now
    wind = np.interp(when, a['time'], a['wind_speed'])
    keep = (a['position_z'] > a['position_z'][0] + FLYING_ABOVE_M) & (when <= a['time'][-1])
    keep &= np.hypot(readings[:, -2], readings[:, -1]) < ALMOST_STILL_M_S
    gaps = np.concatenate([[True], np.diff(a['time']) > LONGEST_GAP_S])
    since = np.arange(len(gaps)) - np.maximum.accumulate(np.where(gaps, np.arange(len(gaps)), 0))
    keep &= since >= LENGTH - 1
    return Flight(row['flight'], 'matrice', row['route'], row['date'], wind, 7, readings, keep,
                  np.abs(a['velocity'][:, 2]) < LEVEL_M_S)


def load(folder):
    with open(os.path.join(folder, 'parameters.csv'), newline='') as f:
        rows = [r for r in csv.DictReader(f) if r['route'] not in ON_THE_GROUND]
    flights = [read_flight(folder, r) for r in rows]
    return [f for f in flights if f.keep.sum() >= FEWEST_MOMENTS]


def sideways(readings):
    """The air's push along the nose and to the left in g, motor speed, and the drone's own speed."""
    x = dict(zip(INPUTS, readings.T))
    push = [sideways_push_g(x['roll_deg'], x['pitch_deg'], x['yaw_deg'] - turn, x['acc_x_g'], x['acc_y_g'])
            for turn in (0, 90)]
    motor = (x['motor1'] + x['motor2'] + x['motor3'] + x['motor4']) / (4 * FULL_MOTOR)
    return np.stack(push, axis=1), motor, readings[:, -2:]


def strength_from(numbers, parts, motor_power):
    """Our formula on both directions at once, then the size of the wind.

    numbers: the two small errors, 1 / drag number, how much the drag curves, and
    the strength it reads when there is no push at all.
    """
    push, motor, speed = parts
    push = (push - numbers[:2]) / motor[:, None] ** motor_power
    size = np.hypot(*push.T) + 1e-6
    wind = push * (numbers[2] + numbers[3] / np.sqrt(size))[:, None] + speed
    return np.sqrt(np.sum(wind ** 2, axis=1) + numbers[4] ** 2)


def smallest_misses(miss, start, steps=60):
    """Least squares for a curved formula: take the straight-line step, and a shorter one if it got worse."""
    now, hold_back = np.array(start, float), 1e-3
    far = miss(now)
    for _ in range(steps):
        nudge = 1e-5 * np.maximum(np.abs(now), 1e-2)
        slopes = np.stack([(miss(now + d) - far) / d.sum() for d in np.diag(nudge)], axis=1)
        square = slopes.T @ slopes
        step = np.linalg.solve(square + hold_back * np.diag(np.diag(square) + 1e-12), slopes.T @ far)
        trying = miss(now - step)
        if trying @ trying < far @ far:
            done = 1 - (trying @ trying) / (far @ far) < 1e-7
            now, far, hold_back = now - step, trying, hold_back / 5
            if done:
                break
        else:
            hold_back *= 5
    return now


def fit_strength(options, training, checking, length):
    """Tries every version of the formula and keeps the best one on the checking flights."""
    inputs, winds = methods.table(training, length)
    best = (np.inf, None, {})
    for power, curved, floor, count in options:
        free = np.array([True, True, True, curved, floor])
        def whole(numbers):
            out = np.zeros(5)
            out[free] = numbers
            return out
        def parts(x, count=count):
            return sideways(methods.last_readings(x, count).mean(axis=1))
        known = parts(inputs)
        start = np.array([0, 0, 20.0, 1.0, 1.0])[free]
        fitted = whole(smallest_misses(
            lambda n: strength_from(whole(n), known, power) - winds, start))
        def guess(x, fitted=fitted, power=power, parts=parts):
            return strength_from(fitted, parts(x), power)
        error = methods.flight_error(guess, checking, length)
        if error < best[0]:
            best = (error, guess, {'motor_power': power, 'readings': count, 'numbers': fitted.tolist()})
    return best[1], best[2]


def fit_formula(training, checking, length, seed):
    return fit_strength([(1, False, False, 5)], training, checking, length)


def fit_tuned(training, checking, length, seed):
    return fit_strength(itertools.product((0, 1, 2), (False, True), (False, True), (1, 5, 10)),
                        training, checking, length)


METHODS = methods.METHODS | {'formula': fit_formula, 'tuned': fit_tuned}


def day(flight):
    return flight.controller


def splits(flights, seed):
    days = sorted({day(f) for f in flights})
    shuffled = [days[i] for i in np.random.default_rng(seed).permutation(len(days))]
    folds = [set(shuffled[i::FOLDS]) for i in range(FOLDS)]
    for i, test_days in enumerate(folds):
        yield 'new_day', test_days, folds[(i + 1) % FOLDS]
    by_wind = sorted(days, key=lambda d: np.mean([f.wind[f.keep].mean() for f in flights if day(f) == d]))
    calm = by_wind[:-WINDY_DAYS]
    check = np.random.default_rng([seed, 97]).permutation(len(calm))[:3]
    yield 'windy_days', set(by_wind[-WINDY_DAYS:]), {calm[i] for i in check}


def run_split(job):
    flights, (test, test_days, check_days), seed = job
    if test_days & check_days:
        raise SystemExit('STOPPED: a day is in two groups.')
    training = [f for f in flights if day(f) not in test_days | check_days]
    checking = [f for f in flights if day(f) in check_days]
    tested = [f for f in flights if day(f) in test_days]
    rows = []
    for method, fit in METHODS.items():
        answer, _ = fit(training, checking, LENGTH, seed)
        for f in tested:
            missed = answer(methods.windows(f, LENGTH)) - methods.true_wind(f, LENGTH)
            basics = {'group': day(f), 'seed': seed, 'history_ms': 1300, 'method': method, 'flight': f.name}
            rows.append(basics | {'test': test, 'error': methods.typical(missed, 0)})
            level = f.level[f.keep]
            if test == 'new_day' and level.sum() >= FEWEST_LEVEL:
                rows.append(basics | {'test': 'hovering', 'error': methods.typical(missed[level], 0)})
    return rows


def summary(rows):
    out = {}
    for test in ('new_day', 'hovering', 'windy_days'):
        mine = [r for r in rows if r['test'] == test]
        out[test] = {m: float(group_errors(mine, m)[1].mean()) for m in METHODS}
        out[test]['flights'] = len({r['flight'] for r in mine})
        out[test]['network_minus_tuned'] = compare(mine)
        out[test]['network_minus_straight'] = compare(mine, second='straight')
    return out


def main(words=None):
    parser = argparse.ArgumentParser(description='Compare our wind estimates outdoors, on public flights.')
    parser.add_argument('folder', help='where parameters.csv and flights/ are')
    parser.add_argument('--save', default='benchmarks/public_flights/results-outdoors.json')
    parser.add_argument('--seeds', type=int, default=len(SEEDS))
    args = parser.parse_args(words)
    flights = load(args.folder)
    print('%d flights on %d days' % (len(flights), len({day(f) for f in flights})))
    jobs = [(flights, split, seed) for seed in range(args.seeds) for split in splits(flights, seed)]
    with ProcessPoolExecutor(os.cpu_count()) as pool:
        rows = [row for part in pool.map(run_split, jobs) for row in part]
    result = {'what': "Side check on other people's flights (CMU delivery drone, doi:10.1184/R1/12683453,"
                      ' CC BY 4.0). Not our data, not our experiment.', 'summary': summary(rows), 'rows': rows}
    save(args.save, result)
    for name, entry in result['summary'].items():
        print(name)
        for key, value in entry.items():
            print('   %-24s %s' % (key, '%.3f' % value if isinstance(value, float) else value))


if __name__ == '__main__':
    main()
