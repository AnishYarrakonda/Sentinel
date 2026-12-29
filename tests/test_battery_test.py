"""Tests drones/battery_test.py with a pretend drone. No radio is opened."""

import csv
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import test_fly_both as pretend  # noqa: E402  (also adds drones/ to the path)
import battery_test  # noqa: E402
import fly_both  # noqa: E402


class BatteryFlightTest(unittest.TestCase):
    type = pretend.FlyBothTest.type
    ctrl_c = pretend.FlyBothTest.ctrl_c

    def setUp(self):
        # battery_test.py changes these, so put them back after each test.
        for name in ('DRONES', 'HOVER_TIME'):
            patch = mock.patch.object(fly_both, name, getattr(fly_both, name))
            patch.start()
            self.addCleanup(patch.stop)
        pretend.FlyBothTest.setUp(self)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name in ('RESULTS_FILE', 'READINGS_FILE', 'LOG_FILE'):
            patch = mock.patch.object(battery_test, name, os.path.join(folder.name, name))
            patch.start()
            self.addCleanup(patch.stop)

    def run_script(self, *words):
        self.screen = io.StringIO()
        with mock.patch.object(sys, 'argv', ['battery_test.py', *words]):
            with redirect_stdout(self.screen):
                battery_test.main()
        return self.screen.getvalue()

    def at(self, prompt, text):
        self.type(text, lambda: prompt in self.screen.getvalue())

    def saved(self):
        with open(battery_test.RESULTS_FILE, newline='') as f:
            return list(csv.DictReader(f))

    def test_one_flight_saves_one_row_and_locks_the_motors(self):
        self.at('Type go', 'go\n')
        self.at('Measure from', 'oops\n')
        self.at('Measure from', '12.5 cm\n')
        text = self.run_script('b1')
        one, two = self.world.one, self.world.two
        self.assertIn('DONE!', text)
        self.assertEqual((one.takeoffs, two.takeoffs), (1, 0))
        self.assertEqual(two.restarts, 0)       # Drone 2 isn't touched at all
        self.assertTrue(one.locked)
        self.assertEqual(one.restarts, 1)       # no restart after the flight
        self.assertAlmostEqual(one.stopped_at - one.took_off_at, 1.5 + 10 + 2, delta=0.8)
        row, = self.saved()
        self.assertEqual((row['battery'], row['finished'], row['landed_cm']),
                         ('B1', 'yes', '12.5'))

    def test_never_flies_without_go(self):
        self.at('Type go', 'q\n')
        self.run_script('W1')
        self.assertEqual(self.world.one.takeoffs, 0)
        self.assertFalse(os.path.exists(battery_test.RESULTS_FILE))

    def test_wrong_words_never_open_the_radio(self):
        with mock.patch.object(battery_test, 'fly_once') as fly:
            for words in ([], ['X1'], ['B'], ['B1', 'W1'], ['results']):
                self.run_script(*words)
            fly.assert_not_called()

    def test_low_battery_does_not_fly(self):
        self.world.one.battery = 4.05
        self.assertIn('battery too low', self.run_script('B1'))
        self.assertEqual(self.world.one.takeoffs, 0)

    def test_drift_lands_and_is_marked_as_stopped_early(self):
        self.world.one.drift_speed = 0.1
        self.at('Type go', 'go\n')
        self.at('Measure from', '35\n')
        self.run_script('W2')
        self.assertEqual(self.saved()[0]['finished'], 'no')
        self.assertLess(self.world.one.stopped_height, 0.02)

    def test_one_enter_lands_and_is_marked_as_stopped_early(self):
        self.at('Type go', 'go\n')
        self.type('\n', lambda: self.world.one.z > 0.4)
        self.at('Measure from', '5\n')
        self.assertNotIn('MOTORS CUT', self.run_script('W2'))
        self.assertLess(self.world.one.stopped_height, 0.02)
        self.assertEqual(self.saved()[0]['finished'], 'no')

    def test_ctrl_c_lands_and_still_saves_the_flight(self):
        self.at('Type go', 'go\n')
        self.ctrl_c(lambda: self.world.one.z > 0.4)
        self.at('Measure from', '5\n')
        self.assertNotIn('MOTORS CUT', self.run_script('W2'))
        self.assertLess(self.world.one.stopped_height, 0.02)
        self.assertEqual(self.saved()[0]['finished'], 'no')

    def test_two_enters_cut_the_motors(self):
        self.at('Type go', 'go\n')
        self.type('\n', lambda: self.world.one.z > 0.4)
        self.type('\n', lambda: self.world.one.z > 0.3)
        self.at('Measure from', '0\n')
        self.assertIn('MOTORS CUT: You pressed ENTER or Ctrl+C twice', self.run_script('W2'))
        self.assertGreater(self.world.one.stopped_height, 0.3)
        self.assertEqual(self.saved()[0]['finished'], 'no')


class NumbersTest(unittest.TestCase):

    def test_measures_only_the_steady_part_of_the_newest_flight(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'r.csv')
            with open(path, 'w', newline='') as f:
                out = csv.writer(f)
                out.writerow(['flight', 'drone', 'seconds', 'reading', 'value'])
                out.writerow(['old', 'Drone 1', 5, 'pm.vbat', 1.0])
                for second, volts, motor in ((0.1, 4.2, 0), (1, 3.0, 65535), (4, 3.8, 32767.5),
                                             (9, 3.6, 32767.5), (13, 3.0, 0)):
                    out.writerow(['new', 'Drone 1', second, 'pm.vbat', volts])
                    for n in '1234':
                        out.writerow(['new', 'Drone 1', second, 'motor.m' + n, motor])
            with mock.patch.object(battery_test, 'READINGS_FILE', path):
                got = battery_test.measure_last_flight()
        self.assertEqual(got['flight'], 'new')
        self.assertAlmostEqual(got['start_volts'], 4.2)
        self.assertAlmostEqual(got['motor_volts'], 1.85)
        self.assertAlmostEqual(got['volts_lost'], 0.5)

    def test_compare(self):
        self.assertEqual(battery_test.compare([1, 2, 3], [4, 5, 6, 7]), 'NOT ENOUGH FLIGHTS')
        self.assertIn('white plug', battery_test.compare([1, 2, 3, 4], [5, 6, 7, 8]))
        self.assertIn('black sleeve', battery_test.compare([5, 6, 7, 8], [1, 2, 3, 4]))
        self.assertIn('no clear', battery_test.compare([1, 2, 3, 5], [5, 6, 7, 8]))

    def test_results_table(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(battery_test, 'RESULTS_FILE', os.path.join(folder, 'r.csv')):
                for n in range(8):
                    kind = 'BW'[n % 2]
                    battery_test.save_result({
                        'flight': str(n), 'battery': kind + '1', 'finished': 'yes',
                        'start_volts': 4.15, 'motor_volts': 2.0 + (kind == 'W') + n / 100,
                        'volts_lost': 0.4 + n / 100, 'landed_cm': float(n)})
                battery_test.save_result({
                    'flight': '9', 'battery': 'W1', 'finished': 'no', 'start_volts': 4.15,
                    'motor_volts': 9.0, 'volts_lost': 9.0, 'landed_cm': 40.0})
                screen = io.StringIO()
                with redirect_stdout(screen):
                    battery_test.show_results()
        text = screen.getvalue()
        self.assertIn('white plug: 4 finished, 1 stopped early', text)
        self.assertEqual(text.count('DIFFERENT: white plug'), 1)
        self.assertEqual(text.count('no clear difference'), 2)
        self.assertNotIn('9.000', text)


if __name__ == '__main__':
    unittest.main()
