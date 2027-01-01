"""The same comparison outdoors, on flights that carried a real wind sensor.

    python -m benchmarks.public_flights.delivery FOLDER_WITH_THE_FILES

The flights are Carnegie Mellon's package delivery drone (doi:10.1184/R1/12683453,
CC BY 4.0): an outdoor DJI Matrice 100 with an ultrasonic wind sensor on a pole.
NOT our data and NOT our experiment. FOLDER needs parameters.csv and the unzipped
flights/ folder from that page.

MAIN QUESTION, written down and committed before the first run: on a day that was
never in training, is the network's typical error smaller than the tuned formula's?
Score: the wind's error forward and sideways together, over every moment in the
air, averaged over flights and then over days.

Also shown, but not the main question:
hovering     The same answers, only at moments when the drone is almost still.
             Our scout will hover.
windy_days   Train on the calmer days, test on the four windiest.

What we had to do to the readings:
- There is no motor reading. Battery power stands in for it: motor speed goes
  roughly with the cube root of power.
- There are about 7 readings a second, so 10 readings cover about 1.3 seconds,
  not 100 ms. The network is still our 10,081 numbers.
- Everything is turned to face where the drone faces. We work out the wind along
  the drone's nose and along its left side, each with its own fit.
- The speed is logged in the drone's own directions, and the wind angle is the
  compass direction the air comes from. We found both, and the 18 degrees between
  the sensor's compass and the drone's heading, by asking that the wind stays as
  steady as possible through 17 flights. No method's score was looked at for that.
"""

import argparse
import csv
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from benchmarks.public_flights import methods
from benchmarks.public_flights.neural_fly import GRAVITY, Flight
from benchmarks.public_flights.run import compare, group_errors, save
from estimator.wind import FULL_MOTOR

LENGTH = 10
SEEDS = range(5)
FOLDS = 6
WINDY_DAYS = 4
COMPASS_OFF_DEG = 18
ON_THE_GROUND = ('A1', 'A2', 'A3')     # tests where it never took off
FLYING_ABOVE_M = 5
LARGEST_POWER_W = 1000                 # only sets the scale of the stand-in
LONGEST_GAP_S = 0.5
ALMOST_STILL_M_S = 1.0
THIN = 3                               # train on every third moment: neighbors are nearly the same
AXES = {'forward': 0.0, 'left': 90.0}
METHODS = methods.METHODS | {'tuned': lambda *a: methods.fit_tuned(*a, turned_options=(False, True))}


def turned(degrees):
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])


def matrix(q):
    x, y, z, w = q.T
    return np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
                     2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
                     2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
                    axis=1).reshape(-1, 3, 3)


def along(a, axis_deg):
    """Our 15 values and the true wind, with x pointing axis_deg left of the nose.

    Their drone has x right, y forward, z up. Their accelerometer and gyro have
    x forward, y right, z down.
    """
    to_ours = np.array([[0.0, 1, 0], [-1, 0, 0], [0, 0, 1]])   # right, forward, up -> forward, left, up
    flip = np.diag([1.0, -1, -1])
    turn = turned(axis_deg)
    R = matrix(a['orientation']) @ to_ours.T                   # room from forward, left, up
    nose = np.arctan2(R[:, 1, 0], R[:, 0, 0])                  # from east, counterclockwise
    level = np.stack([turned(d) for d in np.degrees(nose)]) @ R
    R = turn @ level @ turn.T
    roll, pitch = np.arctan2(R[:, 2, 1], R[:, 2, 2]), -np.arcsin(np.clip(R[:, 2, 0], -1, 1))
    yaw = np.arctan2(R[:, 1, 0], R[:, 0, 0])
    speed = a['velocity'] @ to_ours.T
    power = np.clip(a['battery_voltage'] * a['battery_current'], 1, None)
    motor = np.cbrt(power / LARGEST_POWER_W) * FULL_MOTOR
    come_from = np.radians(90 - (a['wind_angle'] - COMPASS_OFF_DEG)) - nose     # from the nose, leftward
    air = -a['wind_speed'][:, None] * np.stack([np.cos(come_from), np.sin(come_from)], axis=1)
    wind = (air + speed[:, :2]) @ turn[:2, :2].T
    readings = np.column_stack([
        np.degrees(np.stack([roll, pitch, yaw], axis=1)),
        np.degrees(a['angular'] @ flip @ turn.T), a['linear_acceleration'] @ flip @ turn.T / GRAVITY,
        np.repeat(motor[:, None], 4, axis=1), (speed @ turn.T)[:, :2]])
    return readings, wind[:, 0]


def read_flight(folder, row):
    with open(os.path.join(folder, 'flights', row['flight'] + '.csv'), newline='') as f:
        rows = list(csv.DictReader(f))
    a = {k: np.array([float(r[k]) for r in rows]) for k in rows[0]}
    for name, parts in (('orientation', 'xyzw'), ('velocity', 'xyz'), ('angular', 'xyz'),
                        ('linear_acceleration', 'xyz')):
        a[name] = np.stack([a[name + '_' + p] for p in parts], axis=1)
    keep = a['position_z'] > a['position_z'][0] + FLYING_ABOVE_M
    gaps = np.concatenate([[True], np.diff(a['time']) > LONGEST_GAP_S])
    since = np.arange(len(gaps)) - np.maximum.accumulate(np.where(gaps, np.arange(len(gaps)), 0))
    keep &= since >= LENGTH - 1
    found = {}
    for axis, degrees in AXES.items():
        readings, wind = along(a, degrees)
        found[axis] = Flight(row['flight'], 'matrice', row['route'], row['date'], wind, 7, readings, keep)
    return found


def load(folder):
    with open(os.path.join(folder, 'parameters.csv'), newline='') as f:
        rows = [r for r in csv.DictReader(f) if r['route'] not in ON_THE_GROUND]
    flights = [read_flight(folder, r) for r in rows]
    return [f for f in flights if f['forward'].keep.sum() >= 100]


def day(flight):
    return flight['forward'].controller


def strength(flights):
    """How windy these flights were: the typical size of the wind."""
    return float(np.mean([np.sqrt(np.mean(sum(f[a].wind[f[a].keep] ** 2 for a in AXES))) for f in flights]))


def splits(flights, seed):
    days = sorted({day(f) for f in flights})
    shuffled = [days[i] for i in np.random.default_rng(seed).permutation(len(days))]
    folds = [set(shuffled[i::FOLDS]) for i in range(FOLDS)]
    for i, test_days in enumerate(folds):
        yield 'new_day', test_days, folds[(i + 1) % FOLDS]
    by_wind = sorted(days, key=lambda d: strength([f for f in flights if day(f) == d]))
    calm = by_wind[:-WINDY_DAYS]
    check = np.random.default_rng([seed, 97]).permutation(len(calm))[:3]
    yield 'windy_days', set(by_wind[-WINDY_DAYS:]), {calm[i] for i in check}


def thinned(flight):
    keep = flight.keep.copy()
    keep[np.flatnonzero(keep)[np.arange(keep.sum()) % THIN != 0]] = False
    return flight._replace(keep=keep)


def run_split(job):
    flights, (test, test_days, check_days), seed = job
    if test_days & check_days:
        raise SystemExit('STOPPED: a day is in two groups.')
    training = [f for f in flights if day(f) not in test_days | check_days]
    checking = [f for f in flights if day(f) in check_days]
    tested = [f for f in flights if day(f) in test_days]
    rows = []
    for method, fit in METHODS.items():
        missed = {f['forward'].name: [] for f in tested}
        for axis in AXES:
            answer, _ = fit([thinned(f[axis]) for f in training], [thinned(f[axis]) for f in checking],
                            LENGTH, seed)
            for f in tested:
                missed[f['forward'].name].append(
                    answer(methods.windows(f[axis], LENGTH)) - methods.true_wind(f[axis], LENGTH))
        for f in tested:
            far = sum(np.square(m) for m in missed[f['forward'].name])
            own = f['forward'].readings[f['forward'].keep][:, -2:]
            still = np.hypot(*own.T) < ALMOST_STILL_M_S
            basics = {'group': day(f), 'seed': seed, 'history_ms': 1300, 'method': method,
                      'flight': f['forward'].name}
            rows.append(basics | {'test': test, 'error': float(np.sqrt(far.mean()))})
            if test == 'new_day' and still.sum() >= 50:
                rows.append(basics | {'test': 'hovering', 'error': float(np.sqrt(far[still].mean()))})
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
