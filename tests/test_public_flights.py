"""Tests for the side check on public flights. All flights here are made up."""

import unittest

import numpy as np

from benchmarks.public_flights import methods, run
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


if __name__ == '__main__':
    unittest.main()
