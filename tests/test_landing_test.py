"""Tests drones/landing_test.py with pretend drones. No radio is opened."""

import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import test_fly_both as pretend  # noqa: E402  (also adds drones/ to the path)
import fly_both  # noqa: E402
import landing_test  # noqa: E402


class LandingTestTest(unittest.TestCase):
    type = pretend.FlyBothTest.type
    normal = {name: getattr(fly_both, name)
              for name in ('DRONES', 'HOVER_TIME', 'HEIGHT', 'GO_QUIET')}
    assert_landed_by_itself = pretend.FlyBothTest.assert_landed_by_itself

    def setUp(self):
        # landing_test.py changes these, so put them back after each test.
        for name in self.normal:
            patch = mock.patch.object(fly_both, name, self.normal[name])
            patch.start()
            self.addCleanup(patch.stop)
        pretend.FlyBothTest.setUp(self)
        for drone in self.world.drones.values():
            drone.spot = (0.0, 0.0)     # one drone alone starts on X 1
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patch = mock.patch.object(landing_test, 'FOLDER', folder.name)
        patch.start()
        self.addCleanup(patch.stop)
        self.readings = os.path.join(folder.name, 'landing_test_readings.csv')

    def run_script(self, *words):
        self.screen = io.StringIO()
        with mock.patch.object(sys, 'argv', ['landing_test.py', *words]):
            with redirect_stdout(self.screen):
                landing_test.main()
        return self.screen.getvalue()

    def go(self):
        self.type('go\n', lambda: 'Type go' in self.screen.getvalue())

    def test_goes_quiet_and_the_app_lands_it(self):
        for number in '12':
            with self.subTest(drone=number):
                self.setUp()
                self.go()
                text = self.run_script(number)
                flown, other = (self.world.one, self.world.two)[::1 if number == '1' else -1]
                self.assertIn('The app says it landed Drone %s by itself' % number, text)
                self.assertNotIn('PROBLEM', text)
                self.assert_landed_by_itself(flown)
                self.assertTrue(flown.locked)
                self.assertAlmostEqual(flown.highest, 0.4, places=2)
                self.assertEqual((flown.restarts, other.restarts), (1, 0))
                with open(self.readings) as f:
                    self.assertIn('landing.doing,3', f.read())

    def test_an_app_that_never_lands_it_fails_the_test_gently(self):
        self.world.one.app_acts = False
        self.go()
        text = self.run_script('1')
        self.assertIn('it did not land by itself, so we are landing it', text)
        self.assertIn('NOT PASSED', text)
        self.assertEqual(self.world.one.modes, ['up', 'landing'])
        self.assertLess(self.world.one.stopped_height, 0.02)

    def test_enter_twice_still_cuts_while_it_is_quiet(self):
        self.go()
        self.type('\n\n', lambda: 'Going quiet' in self.screen.getvalue()
                  and self.world.one.mode == 'app')
        text = self.run_script('1')
        self.assertIn('MOTORS CUT: You pressed ENTER or Ctrl+C twice', text)
        self.assertIn('NOT PASSED', text)
        self.assertGreater(self.world.one.stopped_height, 0.1)

    def test_enter_before_it_goes_quiet_lands_normally(self):
        self.go()
        self.type('\n', lambda: self.world.one.z > 0.35)
        text = self.run_script('1')
        self.assertNotIn('Going quiet', text)
        self.assertIn('NOT PASSED', text)
        self.assertEqual(self.world.one.modes, ['up', 'landing'])

    def test_radio_pulled_out(self):
        one = self.world.one
        one.happens_at = {5: one.lose_radio}
        self.go()
        text = self.run_script('1', 'unplug')
        self.assertIn('write down what you SAW', text)
        self.assert_landed_by_itself(one)

    def test_radio_never_pulled_out_is_not_a_test(self):
        self.go()
        text = self.run_script('2', 'unplug')
        self.assertIn('NOT TESTED', text)
        self.assertEqual(self.world.two.modes, ['up', 'landing'])

    def test_never_flies_without_go_or_with_wrong_words(self):
        self.type('q\n', lambda: 'Type go' in self.screen.getvalue())
        self.run_script('1')
        self.assertEqual(self.world.one.takeoffs, 0)
        with mock.patch.object(landing_test, 'fly_once') as fly:
            for words in ([], ['3'], ['unplug'], ['1', 'x'], ['1', 'unplug', '2']):
                self.run_script(*words)
            fly.assert_not_called()


if __name__ == '__main__':
    unittest.main()
