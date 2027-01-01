"""Tests for flight/two_marks.py, with a pretend drone. No radio is opened."""

import contextlib
import io
import math
import tempfile
import unittest

from flight import two_marks
from flight.pretend import PretendDrone, PretendTime
from tests.test_flight import Air
from warning import packets


class PatchyDrone(PretendDrone):
    """Can lose one base station at a time. heard: how often each one gets through."""
    heard = (1.0, 1.0)
    jump = 0.0                     # how far off its own position is, in meters

    def _reading(self):
        now = self.time.now_us()
        fresh = getattr(self, 'fresh', [self.angle, self.angle + 1])
        for n, share in enumerate(self.heard):
            if (now // 100_000 * 37 % 100) / 100 < share:       # the same pattern every time
                fresh[n] = self.angle + n
        self.fresh = fresh
        reading = super()._reading()
        return reading | {'angles': tuple(fresh), 'x_m': reading['x_m'] + self.jump}


class Marks(Air):
    """One flight between the X's, and a list of things to break and when."""

    def __init__(self, word='trip', at=None, seed=1, name='Drone 1'):
        self.settings = two_marks.choose_settings(True, name)
        self.x1, self.x2 = two_marks.MARKS[name]
        self.world = PretendTime(seed)
        self.plan = two_marks.make_plan(self.settings, word)
        self.drone = PatchyDrone(self.world, name, (*(at or self.x1), 0.0), motion=self.settings)
        self.drones = {'follower': self.drone}
        self.said, self.typed, self.later = [], [], []
        self.flight = two_marks.MarksFlight(self.settings, self.drones, {'follower': self.plan},
                             self.world.now_us, self.said.append, self.keys)

    def off(self, spot):
        return math.dist(self.drone.position[:2], spot)


class PlanTests(unittest.TestCase):
    def test_it_goes_where_it_should_and_never_jumps(self):
        for name, (x1, x2) in two_marks.MARKS.items():
            self.check(name, 'hover', x1, x1)
            self.check(name, 'trip', x1, x2)

    def check(self, name, word, start, end):
        with self.subTest(name=name, word=word):
            plan = two_marks.make_plan(two_marks.choose_settings(True, name), word)
            here = [plan.spot(n / 100) for n in range(int(plan.end_s * 100) + 50)]
            self.assertEqual(here[0], (*start, 0.0))
            self.assertEqual(here[-1], (*end, two_marks.HEIGHT_M))
            self.assertLess(max(math.dist(a, b) for a, b in zip(here, here[1:])), 0.0035)
            self.assertLessEqual(max(z for _, _, z in here), two_marks.HEIGHT_M)

    def test_real_settings_are_known(self):
        # Every setting it needs is filled in, so it can't stop halfway on an unknown one.
        for name, address in (('Drone 1', 'E7E7E7E7E8'), ('Drone 2', 'E7E7E7E7E9')):
            settings = two_marks.choose_settings(False, name)
            for word in ('hover', 'trip'):
                two_marks.make_plan(settings, word)
            # The same way real_links() finds the address
            self.assertEqual(settings.get('run.follower_drone'), name)
            self.assertTrue(settings.get('drones.' + name).endswith(address))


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
        for name in two_marks.MARKS:
            air = Marks('hover', name=name)
            self.lands(air)
            self.assertLess(air.off(air.x1), 0.03)
            self.assertLess(air.drone.highest, 0.5)

    def test_trip_lands_on_x2(self):
        for seed, name in enumerate(list(two_marks.MARKS) * 3):
            air = Marks(seed=seed, name=name)
            self.lands(air)
            self.assertLess(air.off(air.x2), 0.03)
            self.assertLess(air.drone.highest, 0.5)

    def test_refuses(self):
        for words, at, change in (
                ('from its start spot', (0.2, 0.0), {}),
                ('from its start spot', (0.98, 0.0), {}),
                ('battery too low', None, {'battery_v': 4.0}),
                ('tracking is not steady', None, {'blind': True}),
                ('is turned', None, {'yaw': 90.0}),
                ('landing app', None, {'landing': None})):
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


class SignalTests(unittest.TestCase):
    def patchy(self, *heard, **more):
        air = Marks(name='Drone 2', **more)
        air.drone.heard = heard
        return air

    def test_refuses_a_weak_station(self):
        for heard, number in (((0.98, 0.22), 2), ((0.98, 0.0), 2), ((0.3, 1.0), 1)):
            with self.subTest(heard):
                problems = self.patchy(*heard).listen()
                self.assertEqual(len(problems), 1)
                self.assertIn('base station %d is heard only' % number, problems[0])

    def test_warns_about_a_so_so_station_but_flies(self):
        air = self.patchy(0.98, 0.64)
        self.assertIsNone(air.fly().stopped_early)
        self.assertIn('CAREFUL: base station 2', ' '.join(air.said))
        self.assertAlmostEqual(air.drones['follower'].heard[1],
                               air.flight.drones['follower'].tracking.heard()[1], delta=0.12)

    def test_refuses_if_both_were_gone_at_once(self):
        air = self.patchy(1.0, 1.0)
        air.listen(4)
        air.drone.blind = True
        air.listen(0.4)
        air.drone.blind = False
        self.assertIn('gone at once', ' '.join(air.listen(1)))

    def test_one_station_lost_in_the_air_flies_on(self):
        air = self.patchy(1.0, 1.0)
        air.set_at(4, air.drone, heard=(1.0, 0.0))
        self.assertIsNone(air.fly().stopped_early)
        self.assertLess(air.off(air.x2), 0.03)

    def test_both_lost_in_the_air_comes_down_level(self):
        air = self.patchy(1.0, 1.0)
        air.set_at(6, air.drone, heard=(0.0, 0.0))
        self.assertIn('Lighthouse', air.fly().stopped_early)
        self.assertIsNone(air.drone.dropped_from)
        self.assertIn('level', air.drone.modes)

    def test_a_jump_lands_it_where_it_is(self):
        for jump in (0.15, -0.15, 0.6):
            with self.subTest(jump):
                air = self.patchy(1.0, 1.0)
                air.set_at(6, air.drone, jump=jump)
                flight = air.fly()
                self.assertIn('position jumped', flight.stopped_early)
                self.assertIsNone(air.drone.dropped_from)
                self.assertTrue(air.drone.landed_softly)

    def test_a_small_step_does_not_land_it(self):
        air = self.patchy(1.0, 1.0)
        air.set_at(6, air.drone, jump=0.05)
        self.assertIsNone(air.fly().stopped_early)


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
        for word, number in (('hover', '1'), ('trip', '1'), ('hover', '2'), ('trip', '2')):
            out = io.StringIO()
            with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(out):
                code = two_marks.main([word, '--drone', number, '--pretend', '--out', folder])
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn('Drone %s only' % number, out.getvalue())
            self.assertIn('cm from the X', out.getvalue())

    def test_it_asks_which_drone(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            two_marks.main(['hover', '--pretend'])


if __name__ == '__main__':
    unittest.main()
