"""Where pretend drones end up in the pretend room after trouble."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from sim.room import look_at, room_boxes  # noqa: E402
from sim.run_gust import sim_settings  # noqa: E402
from sim.trouble import (AIRS, CASES, ROLES, Trouble, draw, drone_plans, endless_gust,  # noqa: E402
                         report)

STILL, GUST = AIRS


class TroubleTests(unittest.TestCase):
    def fly(self, case, role='follower', air=STILL, **changes):
        settings = sim_settings({'run.path': 'circle'} | {
            k.replace('__', '.'): v for k, v in changes.items()})
        return Trouble(settings, case, role, air, 0.3).fly()

    def test_every_case_ends_on_the_floor_or_touching_something(self):
        for case in CASES:
            for role in ROLES:
                with self.subTest(case=case, role=role):
                    end = self.fly(case, role)
                    self.assertTrue(end.hit or end.end[2] == 0, end)

    def test_the_landing_app_is_what_stops_the_drop(self):
        gentle = self.fly('loses its radio')
        self.assertFalse(gentle.dropped)
        self.assertLess(gentle.slid_m, 0.3)
        self.assertTrue(self.fly('loses its radio, without our landing app').dropped)

    def test_a_drone_without_tracking_slides_with_the_gust(self):
        still, gust = (self.fly('loses Lighthouse', air=air) for air in AIRS)
        self.assertGreater(gust.end[0], still.end[0] + 0.5)

    def test_it_notices_what_it_touches(self):
        end = self.fly('pushed to the desk side', sim__furniture__desk__y_m=[-1.78, -0.25],
                       sim__furniture__desk__from_flaps_m=[1.5, 3.8],
                       sim__furniture__desk__height_m=1.5)
        self.assertEqual(end.hit, 'desk')
        self.assertGreater(end.end[2], 0)

    def test_the_gust_only_blows_in_front_of_the_fans(self):
        settings = sim_settings()
        wind = endless_gust(settings)
        self.assertGreater(wind((1.5, 0.0, 1.0))[0], 1)
        self.assertAlmostEqual(wind((1.5, 1.6, 1.0))[0], 0, places=3)
        self.assertEqual(wind((-1.0, 0.0, 1.0)), (0, 0, 0))

    def test_report_picture_and_lamp(self):
        ends = [self.fly('loses its radio', air=air) for air in AIRS]
        self.assertEqual(len(report(ends)), 4)
        settings = sim_settings({'run.path': 'circle'})
        with tempfile.TemporaryDirectory() as folder:
            self.assertTrue(os.path.getsize(draw(settings, ends, os.path.join(folder, 'x.png'))))
        self.assertNotIn('lamp', [box.name for box in room_boxes(settings)])
        self.assertEqual(look_at(settings, drone_plans(settings)['follower'], True)['nearest'],
                         'lamp')


if __name__ == '__main__':
    unittest.main()
