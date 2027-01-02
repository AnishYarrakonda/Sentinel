"""Tests the wind estimate, in Python and in C. Nothing here can move hardware."""

import ctypes
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO)

from control.pretend_gust import fly, pretend_training  # noqa: E402
from estimator import train as training  # noqa: E402
from estimator.export_c import short_fingerprint, to_c  # noqa: E402
from estimator.recordings import NotAllowed, load_recordings, split_by_flight  # noqa: E402
from estimator.small_net import SmallNet, squared_error_slope  # noqa: E402
from estimator.wind import FULL_MOTOR, INPUTS, WindEstimator, sideways_push_g  # noqa: E402
from sim.run_gust import sim_settings  # noqa: E402

DRAG, ERROR_G = 0.12, 0.004


def as_rows(readings):
    return np.array([[reading[name] for name in INPUTS] for reading in readings])


def pretend_reading(wind, dice, speed=None):
    """What a perfect accelerometer would feel, from full 3D math done another way."""
    roll, pitch, yaw = dice.uniform(-15, 15), dice.uniform(-15, 15), dice.uniform(-180, 180)
    vx, vy = (dice.uniform(-0.5, 0.5), dice.uniform(-0.5, 0.5)) if speed is None else speed
    motors = [dice.uniform(30000, 45000) for _ in range(4)]
    share = sum(motors) / 4 / FULL_MOTOR
    push = np.array([DRAG * share * (wind - vx) + ERROR_G, DRAG * share * -vy, 0.0])
    r, p, y = map(math.radians, (roll, pitch, yaw))
    turn_x = np.array([[1, 0, 0], [0, math.cos(r), -math.sin(r)], [0, math.sin(r), math.cos(r)]])
    turn_y = np.array([[math.cos(p), 0, math.sin(p)], [0, 1, 0], [-math.sin(p), 0, math.cos(p)]])
    turn_z = np.array([[math.cos(y), -math.sin(y), 0], [math.sin(y), math.cos(y), 0], [0, 0, 1]])
    felt = (turn_z @ turn_y @ turn_x).T @ push + np.array([0, 0, 1.0])     # lift is along its top
    return dict(zip(INPUTS, [roll, pitch, yaw, 0, 0, 0, *felt, *motors, vx, vy]))


def pretend_fitted(seed=0):
    net = SmallNet([150, 56, 28, 1], ['relu', 'relu', 'none'], seed)
    spread = [10, 10, 100, 20, 20, 20, .1, .1, .5, 9e3, 9e3, 9e3, 9e3, .3, .3] * 10
    middle = [0] * 9 + [38000] * 4 + [0, 0]
    return {'simulated': True, 'physics': {'drag': DRAG, 'error_g': ERROR_G}, 'net': net.to_dict(),
            'input_middle': middle * 10, 'input_spread': spread, 'wind_middle': 1.0,
            'wind_spread': 0.5, 'lowest_wind': -0.3, 'highest_wind': 3.0}


class NetTest(unittest.TestCase):

    def test_about_ten_thousand_numbers_as_planned(self):
        settings = sim_settings()
        net = SmallNet([150, *settings.get('estimator.hidden_sizes'), 1], ['relu', 'relu', 'none'])
        self.assertEqual(net.count(), 10081)
        self.assertAlmostEqual(net.count(), settings.get('estimator.model_parameters'), delta=500)

    def test_slopes_match_nudging_each_weight(self):
        """The training math is right if it agrees with nudging a weight and looking."""
        dice = np.random.default_rng(2)
        inputs, answers = dice.normal(size=(6, 4)), dice.normal(size=(6, 2))
        net = SmallNet([4, 5, 3, 2], ['tanh', 'logsig', 'none'], 1)
        steps = net.slopes(inputs, lambda out: squared_error_slope(out, answers))
        def error():
            return ((net.run(inputs) - answers) ** 2).sum()
        for layer, (weight_slopes, bias_slopes) in enumerate(steps):
            for values, slopes in ((net.weights[layer], weight_slopes),
                                   (net.biases[layer], bias_slopes)):
                place = tuple(0 for _ in values.shape)
                values[place] += 1e-5
                up = error()
                values[place] -= 2e-5
                down = error()
                values[place] += 1e-5
                self.assertAlmostEqual((up - down) / 2e-5, slopes[place], places=4)


class PhysicsTest(unittest.TestCase):

    def test_finds_the_wind_at_any_tilt_and_heading(self):
        dice, settings = random.Random(1), sim_settings()
        for wind in (0.0, 0.7, 2.5):
            estimator = WindEstimator(settings, pretend_fitted())
            for i in range(20):
                answer = estimator.update(pretend_reading(wind, dice), 10 * i)
            self.assertAlmostEqual(answer.wind_m_s, wind, places=6)
            self.assertEqual((answer.source, answer.trusted), ('physics', True))

    def test_fit_finds_the_numbers_that_made_the_data(self):
        dice = random.Random(2)
        winds = [dice.uniform(0, 2.5) for _ in range(300)]
        rows = as_rows([pretend_reading(w, dice) for w in winds])
        fit = training.fit_physics(rows, np.array(winds))
        self.assertAlmostEqual(fit['drag'], DRAG, places=6)
        self.assertAlmostEqual(fit['error_g'], ERROR_G, places=6)

    def test_wrong_signs_stop_the_fit(self):
        dice = random.Random(2)
        winds = [dice.uniform(0, 2.5) for _ in range(300)]
        rows = as_rows([pretend_reading(w, dice, (0, 0)) for w in winds])
        with self.assertRaisesRegex(SystemExit, 'signs'):
            training.fit_physics(rows, -np.array(winds))

    def test_push_along_y_is_not_wind_along_x(self):
        self.assertAlmostEqual(float(sideways_push_g(0, 0, 0, 0.0, 0.1)), 0.0)
        self.assertAlmostEqual(float(sideways_push_g(0, 0, 90, 0.0, -0.1)), 0.1)


class FallbackTest(unittest.TestCase):

    def answers(self, fitted, change=None, kind='network'):
        dice = random.Random(5)
        estimator = WindEstimator(sim_settings({'estimator.kind': kind}), fitted)
        found = []
        for i in range(30):
            row, now = pretend_reading(1.0, dice), 10 * i
            if change:
                row, now = change(i, row, now)
            found.append(estimator.update(row, now))
        return found

    def test_network_answers_once_it_has_100_ms(self):
        found = self.answers(pretend_fitted())
        self.assertEqual([a.source for a in found[:4]], ['none'] * 4)
        self.assertEqual({a.source for a in found[4:9]}, {'physics'})
        self.assertIn('network', {a.source for a in found[9:]})

    def test_nonsense_from_the_network_falls_back_to_physics(self):
        for bad in (math.nan, 1e9):
            fitted = pretend_fitted()
            fitted['net']['biases'][-1] = [bad]
            found = self.answers(fitted)
            self.assertEqual({a.source for a in found[9:]}, {'physics'})
            self.assertAlmostEqual(found[-1].wind_m_s, 1.0, places=6)

    def test_missing_or_broken_readings_start_over(self):
        def gap(i, row, now):
            return row, now + (30 if i >= 20 else 0)
        def broken(i, row, now):
            return (row | {'acc_x_g': None} if i == 20 else row), now
        def motors_off(i, row, now):
            return (row | {'motor2': 0} if i == 20 else row), now
        for change in (gap, broken, motors_off):
            found = self.answers(pretend_fitted(), change)
            self.assertEqual((found[20].wind_m_s, found[20].trusted), (None, False))
            self.assertEqual(found[-1].source in ('physics', 'network'), True)

    def test_wind_we_never_trained_on_is_not_trusted(self):
        fitted = pretend_fitted() | {'highest_wind': 0.5}
        self.assertFalse(any(a.trusted for a in self.answers(fitted, kind='physics')))


@unittest.skipUnless(shutil.which('cc'), 'needs a C compiler')
class DroneCodeTest(unittest.TestCase):

    def test_the_c_version_gives_the_same_answers(self):
        source = os.path.join(REPO, 'warning', 'drone_app', 'src')

        class Answer(ctypes.Structure):
            _fields_ = [('wind', ctypes.c_float), ('source', ctypes.c_int),
                        ('trusted', ctypes.c_bool)]
        for kind in ('physics', 'network'):
            with self.subTest(kind), tempfile.TemporaryDirectory() as folder:
                settings, fitted = sim_settings({'estimator.kind': kind}), pretend_fitted(3)
                with open(os.path.join(folder, 'wind_numbers.h'), 'w') as f:
                    f.write(to_c(settings, fitted))
                library = os.path.join(folder, 'wind.so')
                subprocess.run(['cc', '-std=gnu11', '-Wall', '-Werror', '-shared', '-fPIC', '-I',
                                folder, '-I', source, os.path.join(source, 'wind_math.c'), '-lm',
                                '-o', library], check=True)
                c = ctypes.CDLL(library)
                c.windUpdate.restype = Answer
                python, dice, seen = WindEstimator(settings, fitted), random.Random(7), set()
                for i in range(400):
                    row = pretend_reading(dice.uniform(0, 3.3), dice)
                    if i % 97 == 50:
                        row['acc_y_g'] = math.nan
                    got = c.windUpdate((ctypes.c_float * 15)(*[row[n] for n in INPUTS]))
                    want = python.update(row, 10 * i)
                    self.assertEqual(['none', 'physics', 'network'][got.source], want.source)
                    seen.add(want.source)
                    self.assertEqual(got.trusted, want.trusted)
                    if want.wind_m_s is not None:
                        self.assertAlmostEqual(got.wind, want.wind_m_s, delta=2e-3)
                self.assertIn(kind, seen)

    def test_the_drone_can_say_which_fitted_file_it_has(self):
        first, second = pretend_fitted(1), pretend_fitted(2)
        self.assertNotEqual(short_fingerprint(first), short_fingerprint(second))
        self.assertIn('WIND_FINGERPRINT %du' % short_fingerprint(first), to_c(sim_settings(), first))
        self.assertIn('never fly this', to_c(sim_settings(), first))


class TrainingTest(unittest.TestCase):
    """The whole way from pretend flights to an answer. This tests the code, not real accuracy."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.folder = cls.temp.name
        cls.learned, cls.wind = pretend_training(cls.folder, flights=6)
        cls.runs = [os.path.join(cls.folder, name) for name in sorted(os.listdir(cls.folder))]
        cls.settings = sim_settings({'estimator.training_flights': 4,
                                     'estimator.checking_flights': 1,
                                     'estimator.final_test_flights': 1})

    def test_flights_never_share_a_group(self):
        groups = [set(f) for f in self.wind['flights'].values()]
        self.assertEqual([len(g) for g in groups], [4, 1, 1])
        self.assertEqual(len(set.union(*groups)), 6)

    def test_both_ways_beat_guessing_the_average(self):
        error = self.wind['checking_error']
        self.assertLess(error['physics_m_s'], error['always_guessing_the_average_m_s'] / 2)
        self.assertLess(error['network_m_s'], error['always_guessing_the_average_m_s'] / 2)

    def test_the_straight_line_is_shown_next_to_them(self):
        """It is the same kind of fit, so it has to find a wind that really is a sum."""
        dice = np.random.default_rng(1)
        x, check_x = dice.normal(size=(500, 6)), dice.normal(size=(100, 6))
        true = np.array([1.0, -2.0, 0, 0, 0.5, 0])
        fitted = training.fit_straight_line(x, x @ true + 3, check_x, check_x @ true + 3)
        np.testing.assert_allclose(fitted['numbers'], true, atol=0.02)
        for result in (self.wind['checking_error'],
                       training.final_test(self.settings, self.wind, self.runs)):
            self.assertLess(result['straight_line_m_s'],
                            result['always_guessing_the_average_m_s'] / 2)

    def test_final_flights_are_not_scored_until_asked(self):
        self.assertNotIn('final_error', self.wind)
        result = training.final_test(self.settings, self.wind, self.runs)
        self.assertLess(result['network_m_s'], result['always_guessing_the_average_m_s'] / 2)
        with self.assertRaisesRegex(SystemExit, 'not the flights'):
            changed = self.wind | {'flights': {'final_test': ['another flight']}}
            training.final_test(self.settings, changed, self.runs)

    def test_wrong_number_of_flights_stops(self):
        with self.assertRaisesRegex(SystemExit, 'needs 30 flights'):
            training.train(sim_settings(), self.runs)

    def test_only_medium_gusts_may_be_used(self):
        with tempfile.TemporaryDirectory() as folder:
            for gust in ('G-fast', 'G-slow', 'G-asym'):
                run, _, _ = fly(sim_settings({'run.gust_type': gust}), folder)
                for drone in ('scout', 'follower'):
                    with self.assertRaises(NotAllowed):
                        load_recordings([run], drone)

    def test_pretend_data_is_marked(self):
        self.assertTrue(self.wind['simulated'] and self.learned['simulated'])

    def test_split_keeps_whole_flights_together(self):
        recordings = load_recordings(self.runs, 'scout')
        twice = recordings + recordings         # as if each flight had two gusts
        for group in split_by_flight(twice, [4, 1, 1], seed=9):
            names = [r.flight for r in group]
            self.assertTrue(all(names.count(n) == 2 for n in names))

    def test_the_fitted_controller_flies_a_whole_gust(self):
        for kind in ('physics', 'network'):
            settings = sim_settings({'run.test': 'T5', 'run.path': 'ellipse', 'run.random_seed': 8,
                                     'estimator.kind': kind})
            log, follower, estimator = fly(settings, self.folder, self.learned, self.wind,
                                           run_name='2027-01-01_SIM-%s_run01' % kind)
            self.assertIn(kind, estimator.sources)
            self.assertGreater(follower.controller.bracing.size, 0)       # the scout did warn
            self.assertIsNone(follower.controller.learning.off_because)


if __name__ == '__main__':
    unittest.main()
