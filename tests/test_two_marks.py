"""Tests for flight/two_marks.py, with a pretend drone. No radio is opened."""

import contextlib
import io
import math
import tempfile
import unittest

from flight import two_marks
from flight.flight import Flight, run
from flight.pretend import PretendDrone, PretendTime
from tests.test_flight import Air
from warning import packets


class Marks(Air):
    """One flight between the X's, and a list of things to break and when."""

    def __init__(self, word='trip', at=two_marks.X1, seed=1):
        self.settings = two_marks.choose_settings(pretend=True)
        self.world = PretendTime(seed)
        self.plan = two_marks.make_plan(self.settings, word)
        self.drone = PretendDrone(self.world, 'Drone 1', (*at, 0.0), motion=self.settings)
        self.drones = {'follower': self.drone}
        self.said, self.typed, self.later = [], [], []
        self.flight = Flight(self.settings, self.drones, {'follower': self.plan},
                             self.world.now_us, self.said.append, self.keys)

    def off(self, spot):
        return math.dist(self.drone.position[:2], spot)


class PlanTests(unittest.TestCase):
    def test_it_goes_where_it_should_and_never_jumps(self):
        settings = two_marks.choose_settings(pretend=True)
        for word, end in (('hover', two_marks.X1), ('trip', two_marks.X2)):
            plan = two_marks.make_plan(settings, word)
            here = [plan.spot(n / 100) for n in range(int(plan.end_s * 100) + 50)]
            self.assertEqual(here[0], (*two_marks.X1, 0.0))
            self.assertEqual(here[-1], (*end, two_marks.HEIGHT_M))
            self.assertLess(max(math.dist(a, b) for a, b in zip(here, here[1:])), 0.0035)
            self.assertLessEqual(max(z for _, _, z in here), two_marks.HEIGHT_M)

    def test_real_settings_are_known(self):
        # Every setting it needs is filled in, so it can't stop halfway on an unknown one.
        settings = two_marks.choose_settings(pretend=False)
        for word in ('hover', 'trip'):
            two_marks.make_plan(settings, word)
        self.assertEqual(settings.get('run.follower_drone'), 'Drone 1')
        self.assertTrue(settings.get('drones.Drone 1').endswith('E7E7E7E7E8'))


class FlyingTests(unittest.TestCase):
    def lands(self, air, why=None):
        flight = air.fly()
        if why is None:
            self.assertIsNone(flight.stopped_early)
        else:
            self.assertIn(why, flight.stopped_early)
        self.assertIsNone(air.drone.dropped_from, 'it dropped')
        self.assertTrue(air.drone.landed_softly)
        self.assertTrue(air.drone.locked)
        return flight

    def test_hover_lands_on_x1(self):
        air = Marks('hover')
        self.lands(air)
        self.assertLess(air.off(two_marks.X1), 0.03)
        self.assertLess(air.drone.highest, 0.5)

    def test_trip_lands_on_x2(self):
        for seed in range(5):
            air = Marks(seed=seed)
            self.lands(air)
            self.assertLess(air.off(two_marks.X2), 0.03)
            self.assertLess(air.drone.highest, 0.5)

    def test_refuses(self):
        for words, at, change in (
                ('from its start spot', (0.2, 0.0), {}),
                ('from its start spot', two_marks.X2, {}),
                ('battery too low', two_marks.X1, {'battery_v': 4.0}),
                ('tracking is not steady', two_marks.X1, {'blind': True}),
                ('is turned', two_marks.X1, {'yaw': 90.0}),
                ('landing app', two_marks.X1, {'landing': None})):
            with self.subTest(words):
                air = Marks(at=at)
                for name, value in change.items():
                    setattr(air.drone, name, value)
                self.assertIn(words, ' '.join(air.listen()))
                self.assertEqual(air.drone.modes, [])

    def test_refuses_a_wandering_position(self):
        air = Marks()
        self.assertEqual(air.listen(), [])
        for step in range(20):
            air.drone.position[1] = 0.04 * (-1) ** step
            air.listen(0.3)
        self.assertIn('wandering', ' '.join(air.listen(0.1)))

    def test_lost_radio_lands_it(self):
        # In the climb, over X 1, on the way, over X 2, and while landing
        for seconds in (1.0, 3.0, 6.0, 9.0, 11.5):
            with self.subTest(seconds):
                air = Marks()
                air.set_at(seconds, air.drone, radio=False)
                flight = air.fly()
                self.assertTrue(flight.stopped_early)
                air.world.sleep(4)         # it locks itself 3 s after its motors stop
                self.assertIsNone(air.drone.dropped_from)
                self.assertTrue(air.drone.landed_softly)
                self.assertEqual(air.drone.landing.doing, packets.LOCKED)

    def test_enter_lands_and_twice_cuts(self):
        air = Marks()
        air.at(6, lambda: air.typed.append('\n'))
        self.lands(air, 'ENTER')
        air = Marks()
        air.at(6, lambda: air.typed.append('\n'))
        air.at(6.5, lambda: air.typed.append('\n'))
        self.assertIn('MOTORS CUT', air.fly().stopped_early)
        self.assertIsNotNone(air.drone.dropped_from)

    def test_pushed_off_its_line_lands(self):
        air = Marks()
        air.set_at(6, air.drone, push=[0.0, 4.5, 0.0])
        air.set_at(7, air.drone, push=[0.0, 0.0, 0.0])
        self.lands(air, 'from its spot')

    def test_going_up_cuts_it_low(self):
        air = Marks()
        air.set_at(6, air.drone, push=[0.0, 0.0, 14.0])
        air.fly()
        self.assertLess(air.drone.dropped_from, two_marks.CUT_ABOVE_M + 0.3)

    def test_lost_tracking_comes_down_level(self):
        air = Marks()
        air.set_at(6, air.drone, blind=True)
        self.assertIn('Lighthouse', air.fly().stopped_early)
        self.assertIsNone(air.drone.dropped_from)
        self.assertIn('level', air.drone.modes)


class ReportTests(unittest.TestCase):
    def rows(self, *motors):
        return [{'command_z_m': 0.4, 'x_m': 0.98, 'y_m': 0.0, 'z_m': 0.4,
                 **{'motor%d' % n: m for n, m in enumerate(motors, 1)}}] * 3

    def test_one_motor_that_works_harder_is_called_out(self):
        level = 39321       # 60%
        lines = two_marks.motor_report(self.rows(level, 48496, level, level), None)
        self.assertIn('MOTOR 2 WORKS HARDER', ' '.join(lines))      # 74%, as on 28 Dec
        lines = two_marks.motor_report(self.rows(level, 42000, level, level), None)
        self.assertEqual(len(lines), 1)

    def test_whole_program(self):
        for word in ('hover', 'trip'):
            out = io.StringIO()
            with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(out):
                code = two_marks.main([word, '--pretend', '--out', folder])
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn('cm from the X', out.getvalue())


if __name__ == '__main__':
    unittest.main()
