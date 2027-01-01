"""The map of when a warning helps, in simulation. These check the code, not the answer."""

import contextlib
import csv
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from control.freeze import NotFrozen  # noqa: E402
from control.pretend_gust import pretend_training  # noqa: E402
from control.warning_response import WarningResponse  # noqa: E402
from shared.settings import load  # noqa: E402
from sim import warning_map  # noqa: E402

INPUTS = warning_map.read_inputs()
NOW = warning_map.middle(INPUTS)


def fly(test='T2', gust='G-slow', spacing='main', delay=0, seed=1, **numbers):
    return warning_map.fly(NOW | numbers, test, gust, spacing, delay, seed, 1.0, 200)


def sweep_rows(*benefits):
    """Rows with these benefits in cm, out of 10 cm, at 0, 100, 200 ms and so on."""
    return [{'delay_ms': 100 * i, 'benefit_cm': b, 'no_warning_cm': 10.0, 'warning_cm': 10.0 - b}
            for i, b in enumerate(benefits)]


class OneGustTests(unittest.TestCase):
    def test_a_warning_that_comes_after_everything_changes_nothing_at_all(self):
        without, late = fly('T1'), fly(delay=10_000)
        self.assertEqual(without['off'], late['off'])
        self.assertNotEqual(without['off'], fly()['off'])

    def test_a_warning_that_comes_after_the_gust_is_ignored_like_in_a_real_flight(self):
        without = fly('T1', spacing='near')
        late = fly(spacing='near', delay=400)
        self.assertLess(late['lead_ms'], 0)
        self.assertEqual(without['off'], late['off'])

    def test_a_late_second_message_still_counts_if_the_first_came_in_time(self):
        heard = []

        def note(response, warning, arrival):
            heard.append((warning.is_update, arrival is None))
            was(response, warning, arrival)

        was = WarningResponse.warn
        with mock.patch.object(WarningResponse, 'warn', note):
            both = fly()
        self.assertEqual(heard, [(False, False), (True, True)])
        first_only = mock.patch.object(WarningResponse, 'warn', lambda response, warning, arrival:
                                       None if warning.is_update else was(response, warning, arrival))
        with first_only:
            self.assertNotEqual(both['off'], fly()['off'])

    def test_delay_and_a_smaller_gap_both_shorten_the_head_start(self):
        first = fly()['lead_ms']
        self.assertAlmostEqual(first - fly(delay=300)['lead_ms'], 300, delta=15)
        # 0.75 m less at 2.5 m/s is 300 ms. The follower also moves while the gust is on its way
        self.assertAlmostEqual(first - fly(spacing='near')['lead_ms'], 300, delta=60)

    def test_with_no_gust_at_the_follower_only_the_warning_can_move_it(self):
        calm = fly('T1', follower_wind_share=0.0)
        self.assertEqual(warning_map.pushed_cm(calm, calm), 0)
        self.assertGreater(warning_map.pushed_cm(fly(follower_wind_share=0.0), calm), 0.1)
        self.assertGreater(warning_map.pushed_cm(fly('T1'), calm), 0.5)

    def test_wind_too_weak_to_notice_gives_no_warning(self):
        self.assertFalse(fly(wind_at_scout_m_s=0.5)['warned'])


class CrossingTests(unittest.TestCase):
    def test_it_follows_the_plan(self):
        found, _ = warning_map.crossing(sweep_rows(3, 1, -1, -2), smallest=10)
        self.assertAlmostEqual(found, 150)

    def test_it_says_why_there_is_none(self):
        self.assertEqual(warning_map.crossing(sweep_rows(3, 2, 1), 10),
                         (None, 'still helps at 200 ms'))
        self.assertEqual(warning_map.crossing(sweep_rows(0.5, -1, -1), 10),
                         (None, 'benefit too small to start with'))

    def test_80_gusts_can_show_about_11_percent(self):
        self.assertAlmostEqual(warning_map.smallest_seen(NOW, load()), 11.1, places=1)


class InputTests(unittest.TestCase):
    def test_every_draw_stays_inside_its_range(self):
        for world in warning_map.draw_worlds(INPUTS, 20):
            for name, one in INPUTS.items():
                self.assertTrue(one['low'] <= world[name] <= one['high'], name)

    def test_a_number_without_a_source_is_refused(self):
        with tempfile.NamedTemporaryFile('w', suffix='.toml') as f:
            f.write('[rise_ms]\nmiddle = 60\nlow = 40\nhigh = 250\nfrom_phase_0 = true\nwhere = "?"')
            f.flush()
            with self.assertRaises(ValueError):
                warning_map.read_inputs(f.name)


def flown_for_real():
    """Inputs, settings and a fitted file that look measured."""
    inputs = {name: one | {'where': 'measured: pretend, for this test'} for name, one in INPUTS.items()}
    settings = load().changed({
        'analysis.delay_sweep_gust': 'G-slow', 'warning_response.lean_deg_per_m_s': 1.0,
        'warning_response.start_early_ms': 200, 'learning.learn_rate': 40,
        'learning.speed_pull': 10, 'learning.ignore_below_m_s': 0.005, 'learning.forget_per_s': 0.3,
        'warning.detect_above_m_s': NOW['detect_above_m_s'], 'warning.radio_hop_ms': 9,
        'warning.watch_before_sending_ms': NOW['watch_before_sending_ms']})
    return inputs, settings


class PredictionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            cls.learned = pretend_training(folder, flights=3)[0]
        with mock.patch.multiple(warning_map, LEANS=(1.0,), EARLY_MS=(200,)):
            cls.rows, cls.drawn = warning_map.predict(INPUTS, cls.learned, 1, 2, (2.0,))

    def freeze(self, folder, inputs, settings, **learned):
        return warning_map.freeze('v1', inputs, self.rows, self.drawn, settings,
                                  self.learned | learned, folder)

    def test_todays_guesses_can_not_be_frozen(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(NotFrozen) as why:
                self.freeze(folder, INPUTS, load())
            self.assertIn('wind_at_scout_m_s is still a guess', str(why.exception))
            with self.assertRaises(NotFrozen):           # fitted to pretend flights
                self.freeze(folder, *flown_for_real())
            inputs, settings = flown_for_real()
            with self.assertRaises(NotFrozen):           # not the number the drones fly with
                self.freeze(folder, inputs, settings.changed({'warning.radio_hop_ms': 12}),
                            simulated=False)
            self.assertEqual(os.listdir(folder), [])

    def test_the_command_stops_at_once_today(self):
        with self.assertRaises(NotFrozen), mock.patch.object(warning_map, 'predict') as flown:
            warning_map.main(['--freeze', 'v1'])
        flown.assert_not_called()

    def test_a_frozen_prediction_can_be_drawn_under_real_flights_but_not_changed(self):
        with tempfile.TemporaryDirectory() as folder:
            file, saved = self.freeze(folder, *flown_for_real(), simulated=False)
            with self.assertRaises(FileExistsError):
                self.freeze(folder, *flown_for_real(), simulated=False)
            flights = os.path.join(folder, 'gusts_measured.csv')
            with open(flights, 'w', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['controller', 'warning', 'delay_ms', 'gust', 'spacing', 'average_cm'])
                writer.writerows([['learning', 'none', 0, 'G-slow', 'main', cm] for cm in (4, 6)])
                writer.writerow(['learning', 'scout', 100, 'G-slow', 'main', 4])
                writer.writerow(['pid', 'scout', 0, 'G-slow', 'main', 4])      # nothing to compare to
            points = warning_map.read_flights(flights)
            self.assertEqual([(p['delay_ms'], round(p['percent'])) for p in points], [(100, 20)])
            with contextlib.redirect_stdout(io.StringIO()) as said:
                warning_map.main(['--show', file, '--flights', flights, '--out', folder])
            self.assertIn('PREDICTION v1', said.getvalue())
            self.assertNotIn('PLACEHOLDER', said.getvalue())
            for name in ('.png', '-ranges.png', '.csv', '-draws.csv', '.txt'):
                self.assertTrue(os.path.getsize(os.path.join(folder, 'SIM-warning-map' + name)))
            saved['predicted_crossing_ms'] = 300
            with open(file, 'w') as f:
                json.dump(saved, f)
            with self.assertRaises(NotFrozen):
                warning_map.load_prediction(file)

    def test_todays_tables_say_they_are_a_placeholder(self):
        self.assertIn('PLACEHOLDER', warning_map.PLACEHOLDER)
        words = warning_map.tables(INPUTS, self.rows, self.drawn, load())
        self.assertIn('WHICH GUESS MATTERS MOST', words)


if __name__ == '__main__':
    unittest.main()
