"""Tests for the side check on public flights. All flights here are made up."""

import unittest

import numpy as np

from benchmarks.public_flights import delivery, methods, run
from benchmarks.public_flights.neural_fly import Flight, readings_from
from estimator.wind import INPUTS, sideways_push_g


def lean(pitch):
    c, s = np.cos(pitch), np.sin(pitch)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def made_up(name, wind, dice, controller='a', path='figure8', vehicle='custom', count=120):
    """A flight that follows our formula exactly: push = 0.05 x motor x (wind - speed)."""
    speed = 0.5 * np.sin(np.arange(count) / 9 + dice.uniform(0, 6))
    motor = dice.uniform(0.4, 0.6, count)
    x = {n: np.zeros(count) for n in INPUTS}
    x.update(acc_x_g=0.05 * motor * (wind - speed), acc_z_g=np.ones(count), vx_m_s=speed)
    x.update({'motor%d' % i: motor * 65535 for i in range(1, 5)})
    return Flight(name, vehicle, path, controller, wind, 50, np.stack([x[n] for n in INPUTS], axis=1))


def fleet():
    dice = np.random.default_rng(0)
    out = [made_up('r%g' % w, w, dice, path='random3') for w in (0, 1, 2, 3, 6)]
    out += [made_up('%s%g' % (c, w), w, dice, c) for c in 'abc' for w in (0, 4, 8)]
    out += [made_up('i%g' % w, w, dice, vehicle='intel') for w in (0, 1, 2, 3)]
    return out + [made_up('swing', 5, dice)._replace(wind=None)]


class ReadingTest(unittest.TestCase):
    def test_a_hovering_drone_leaning_into_their_wind_feels_a_push_downwind(self):
        # Their wind blows toward -x, so the drone leans toward +x to stay put.
        R = np.repeat(lean(np.radians(10))[None], 5, axis=0)
        r = readings_from(np.arange(5) * 0.02, np.zeros((5, 3)), R, np.full((5, 4), 1000.0))
        x = dict(zip(INPUTS, r.T))
        push = sideways_push_g(x['roll_deg'], x['pitch_deg'], x['yaw_deg'], x['acc_x_g'], x['acc_y_g'])
        np.testing.assert_allclose(push, np.tan(np.radians(10)), rtol=1e-6)
        np.testing.assert_allclose(x['yaw_deg'], 0, atol=1e-9)

    def test_speeding_up_without_leaning_is_also_a_push(self):
        v = np.zeros((5, 3))
        v[:, 0] = -np.arange(5) * 0.02 * 9.81 * 0.1     # 0.1 g toward their -x
        r = readings_from(np.arange(5) * 0.02, v, np.repeat(np.eye(3)[None], 5, axis=0), np.ones((5, 4)))
        np.testing.assert_allclose(r[:, INPUTS.index('acc_x_g')], 0.1, rtol=1e-6)
        self.assertTrue((r[:, INPUTS.index('vx_m_s')] > 0).all())

    def test_the_worked_out_gyro_matches_a_steady_turn(self):
        R = np.stack([lean(0.01 * i) for i in range(6)])   # 0.5 rad/s around their y
        r = readings_from(np.arange(6) * 0.02, np.zeros((6, 3)), R, np.ones((6, 4)))
        np.testing.assert_allclose(r[:, INPUTS.index('gyro_y_deg_s')], -np.degrees(0.5), rtol=1e-3)

    def test_a_gyro_in_room_directions_is_turned_into_the_drones_own(self):
        R = np.repeat(lean(np.radians(90))[None], 3, axis=0)
        turning = np.repeat([[0, 0, 1.0]], 3, axis=0)      # around the room's up
        r = readings_from(np.arange(3) * 0.02, np.zeros((3, 3)), R, np.ones((3, 4)), turning)
        np.testing.assert_allclose(np.abs(r[:, 3:6]), [[np.degrees(1), 0, 0]] * 2, atol=1e-9)


class MethodTest(unittest.TestCase):
    def test_both_formulas_find_the_wind_when_the_physics_is_true(self):
        dice = np.random.default_rng(1)
        train = [made_up(str(w), w, dice) for w in (0, 2, 6)]
        check, test = [made_up('c', 4, dice)], made_up('t', 5, dice)
        for fit in (methods.fit_formula, methods.fit_tuned):
            guess, _ = fit(train, check, 5, 0)
            self.assertLess(methods.typical(guess(methods.windows(test, 5)), 5), 0.05)

    def test_windows_hold_readings_in_order(self):
        f = made_up('a', 1, np.random.default_rng(2), count=8)
        w = methods.windows(f, 5)
        self.assertEqual(w.shape, (4, 75))
        np.testing.assert_array_equal(w[1].reshape(5, 15), f.readings[1:6])

    def test_network_size_matches_ours_at_ten_readings(self):
        dice = np.random.default_rng(3)
        train = [made_up(str(w), w, dice, count=30) for w in (0, 2, 6)]
        _, notes = methods.fit_network(train, [made_up('c', 4, dice, count=30)], 10, 0, rounds=1)
        self.assertEqual(notes['numbers'], 10081)


class SplitTest(unittest.TestCase):
    def test_no_flight_and_no_left_out_wind_is_ever_in_training(self):
        for seed in range(5):
            for test, group, train, check, tested in run.splits(fleet(), seed):
                names = [{f.name for f in part} for part in (train, check, tested)]
                self.assertTrue(all(names))
                self.assertEqual(sum(map(len, names)), len(set().union(*names)))
                if test in ('new_wind', 'other_drone'):
                    left_out = {f.wind for f in tested}
                    self.assertFalse(left_out & {f.wind for f in train + check})
                if test == 'new_flight':
                    self.assertFalse({f.controller for f in tested} & {f.controller for f in train + check})
                if test == 'new_path':
                    self.assertEqual({f.path for f in train + check}, {'random3'})

    def test_swing_finds_the_middle_and_the_size(self):
        t = np.arange(2500) / 50
        found = run.swing(8.5 + 2.4 * np.sin(t + 1), 50)
        self.assertAlmostEqual(found['middle'], 8.5, places=6)
        self.assertAlmostEqual(found['swing'], 2.4, places=6)

    def test_compare_counts_groups_and_points_the_right_way(self):
        rows = [{'group': g, 'flight': g, 'method': m, 'error': e}
                for g in 'abc' for m, e in (('network', 1.0), ('tuned', 2.0))]
        found = run.compare(rows)
        self.assertEqual((found['groups'], found['groups_first_wins']), (3, 3))
        self.assertAlmostEqual(found['difference'], -1)


def delivery_log(nose_deg=0.0, lean_deg=0.0, speed=(0.0, 0.0), wind_speed=0.0, come_from=0.0, count=4):
    """Their log for a level flight. nose_deg is the compass heading. speed is right, forward."""
    half = np.radians(-nose_deg) / 2
    lean_half = np.radians(lean_deg) / 2                      # around their x: nose up is positive
    q = [np.cos(half) * np.sin(lean_half), np.sin(half) * np.sin(lean_half),
         np.sin(half) * np.cos(lean_half), np.cos(half) * np.cos(lean_half)]
    same = lambda row: np.repeat(np.array([row], float), count, axis=0)
    return {'orientation': same(q), 'velocity': same([*speed, 0]), 'angular': same([0, 0, 0]),
            'linear_acceleration': same([0, 0, -9.81]), 'battery_voltage': np.full(count, 20.0),
            'battery_current': np.full(count, 20.0), 'wind_speed': np.full(count, wind_speed),
            'wind_angle': np.full(count, come_from + delivery.COMPASS_OFF_DEG)}


class DeliveryTest(unittest.TestCase):
    def test_flying_fast_in_still_air_means_no_wind(self):
        for nose in (0, 90, 200):                             # air comes from straight ahead
            log = delivery_log(nose, speed=(0, 8), wind_speed=8, come_from=nose)
            for axis in (0, 90):
                np.testing.assert_allclose(delivery.along(log, axis)[1], 0, atol=1e-9)

    def test_wind_directions(self):
        # Hovering with the nose north. Wind from the south pushes forward, from the east pushes left.
        for come_from, forward, left in ((180, 5, 0), (90, 0, 5), (0, -5, 0), (270, 0, -5)):
            log = delivery_log(wind_speed=5, come_from=come_from)
            np.testing.assert_allclose(delivery.along(log, 0)[1], forward, atol=1e-9)
            np.testing.assert_allclose(delivery.along(log, 90)[1], left, atol=1e-9)

    def test_leaning_and_speed_use_our_directions(self):
        log = delivery_log(nose_deg=130, lean_deg=-10, speed=(1, 4))    # nose down, sliding right
        x = dict(zip(INPUTS, delivery.along(log, 0)[0][0]))
        self.assertAlmostEqual(x['pitch_deg'], 10)            # ours: nose down is positive
        self.assertAlmostEqual(x['roll_deg'], 0)
        self.assertAlmostEqual(x['yaw_deg'], 0)
        self.assertAlmostEqual(x['acc_z_g'], 1)
        self.assertAlmostEqual(x['vx_m_s'], 4)
        self.assertAlmostEqual(x['vy_m_s'], -1)

    def test_a_drone_leaning_forward_to_hover_feels_a_push_backward_on_both_axes(self):
        # Level push of 0.1 g toward the tail: a hover leaned forward, seen by a tilted accelerometer.
        lean = np.arctan(0.1)
        log = delivery_log(lean_deg=-np.degrees(lean))
        lift = 1 / np.cos(lean)                               # what holds it up, along its top
        force_forward, force_up = -0.1, 0.0                   # the air's push, in g, level
        c, s = np.cos(lean), np.sin(lean)
        felt = [force_forward * c - force_up * s, 0, -(lift + force_forward * s)]
        log['linear_acceleration'][:] = np.array(felt) * 9.81
        def push(axis):
            x = dict(zip(INPUTS, delivery.along(log, axis)[0].T))
            return sideways_push_g(x['roll_deg'], x['pitch_deg'], x['yaw_deg'], x['acc_x_g'], x['acc_y_g'])
        np.testing.assert_allclose(push(0), -0.1, atol=1e-6)
        np.testing.assert_allclose(push(90), 0, atol=1e-6)

    def test_days_never_mix(self):
        dice = np.random.default_rng(0)
        flights = []
        for d in range(18):
            f = made_up('f%d' % d, np.full(120, float(d)), dice, 'day%02d' % d)
            flights.append({a: f._replace(keep=np.ones(120, bool)) for a in delivery.AXES})
        for seed in range(5):
            seen = []
            for test, test_days, check_days in delivery.splits(flights, seed):
                self.assertFalse(test_days & check_days)
                if test == 'new_day':
                    seen += test_days
                else:
                    self.assertEqual(test_days, {'day14', 'day15', 'day16', 'day17'})
            self.assertEqual(sorted(seen), ['day%02d' % d for d in range(18)])

    def test_windows_skip_moments_we_do_not_keep(self):
        f = made_up('a', np.arange(20.0), np.random.default_rng(1), count=20)
        f = f._replace(keep=np.arange(20) % 2 == 1)
        np.testing.assert_array_equal(methods.true_wind(f, 10), np.arange(9, 20, 2))
        self.assertEqual(len(methods.windows(f, 10)), 6)


if __name__ == '__main__':
    unittest.main()
