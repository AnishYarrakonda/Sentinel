"""The pretend room: does the geometry add up, and does the picture get made?"""

import contextlib
import glob
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from flight.gust_session import drone_plans  # noqa: E402
from shared.settings import SettingUnknown, load  # noqa: E402
from sim import fly_room  # noqa: E402
from sim.room import (Box, crosses, gap_to, in_the_way, look_at, move_needed,  # noqa: E402
                      room_boxes, station_spot)
from sim.run_gust import sim_settings  # noqa: E402

CUBE = Box('cube', 'furniture', (0.0, 0.0, 0.0), (1.0, 1.0, 1.0))


class GeometryTests(unittest.TestCase):
    def test_gap(self):
        self.assertEqual(gap_to(CUBE, (0.5, 0.5, 0.5)), 0)
        self.assertAlmostEqual(gap_to(CUBE, (3.0, 0.5, 0.5)), 2)
        self.assertAlmostEqual(gap_to(CUBE, (4.0, 5.0, 0.5)), 5)

    def test_line_through_a_box(self):
        self.assertTrue(crosses(CUBE, (-1, 0.5, 0.5), (2, 0.5, 0.5)))
        self.assertTrue(crosses(CUBE, (-1, -1, -1), (2, 2, 2)))
        self.assertFalse(crosses(CUBE, (-1, 0.5, 1.1), (2, 0.5, 1.1)), 'over the top')
        self.assertFalse(crosses(CUBE, (-2, 0.5, 0.5), (-1, 0.5, 0.5)), 'stops before it')
        self.assertFalse(crosses(CUBE, (-1, 0.5, 0.5), (0.5, 3, 0.5)), 'passes the corner')

    def test_everything_is_inside_the_room(self):
        settings = sim_settings()
        boxes = room_boxes(settings)
        for number in (1, 2):
            spot = station_spot(settings, number)
            for box in boxes:
                self.assertGreater(gap_to(box, spot), 0, '%d is inside the %s' % (number, box.name))
        self.assertIsNone(in_the_way(boxes, station_spot(settings, 1), station_spot(settings, 2)))

    def test_real_settings_still_say_unknown(self):
        with self.assertRaises(SettingUnknown):
            room_boxes(load())


class ViewTests(unittest.TestCase):
    def look(self, role='scout', **changes):
        settings = sim_settings({k.replace('__', '.'): v for k, v in changes.items()})
        plans = drone_plans(settings)
        return look_at(settings, plans[role]), settings, plans

    # Something as big as the white cabinet, between the desk side wall and the drones
    BY_THE_WALL = {'sim__furniture__desk__from_flaps_m': [1.60, 3.00],
                   'sim__furniture__desk__y_m': [-1.80, -1.20]}

    def test_something_low_blocks_nothing(self):
        for role in ('scout', 'follower'):
            views = self.look(role, sim__furniture__desk__height_m=1.0,
                              **self.BY_THE_WALL)[0]['views']
            self.assertEqual([v['by'] for v in views.values()], [[]] * 4)

    def test_something_tall_blocks_station_2_only(self):
        seen, settings, plans = self.look(sim__furniture__desk__height_m=2.05, **self.BY_THE_WALL)
        self.assertEqual(seen['views'][2, 'path']['by'], ['desk'])
        self.assertEqual(seen['views'][2, 'path']['blocked'], 1.0)
        self.assertEqual(seen['views'][1, 'path']['by'], [])
        self.assertGreater(move_needed(settings, plans, 2, 'middle'), 0)
        self.assertEqual(move_needed(settings, plans, 1, 'up'), 0)

    def test_both_stations_see_everything(self):
        for role in ('scout', 'follower'):
            for path in ('line', 'circle', 'ellipse', 'helix', 'across'):
                views = self.look(role, run__path=path)[0]['views']
                self.assertEqual([v['by'] for v in views.values()], [[]] * 4, (role, path))

    def test_room_left_matches_a_hand_calculation(self):
        # The line comes within 0.45 m of the flaps. Take off 0.30 m and half the drone.
        seen = self.look(run__path='line')[0]
        self.assertEqual(seen['nearest'], 'fan wall')
        self.assertAlmostEqual(seen['room_left_m'], 0.45 - 0.30 - 0.0651, places=3)

    def test_something_on_the_path_is_noticed(self):
        seen = self.look('follower', sim__furniture__desk__y_m=[-2.03, 0.5],
                         sim__furniture__desk__from_flaps_m=[2.0, 4.0],
                         sim__furniture__desk__height_m=1.3)[0]
        self.assertEqual(seen['nearest'], 'desk')
        self.assertLess(seen['room_left_m'], 0)


class PictureTests(unittest.TestCase):
    def test_one_flight_makes_one_picture(self):
        with tempfile.TemporaryDirectory() as folder:
            with contextlib.redirect_stdout(io.StringIO()) as said:
                self.assertEqual(fly_room.main(['--path', 'ellipse', '--out', folder]), 0)
            self.assertIn('PRETEND DATA', said.getvalue())
            pictures = glob.glob(os.path.join(folder, '*SIM-room*', 'room_from_above.png'))
            self.assertEqual(len(pictures), 1)

    def test_never_draws_a_real_flight(self):
        with self.assertRaises(ValueError):
            fly_room.draw('flight_logs/2027-01-02_Main-gusts_run01', 'x.png')


if __name__ == '__main__':
    unittest.main()
