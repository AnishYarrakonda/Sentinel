"""Runs whole pretend gusts and checks the logs. No hardware is touched."""

import glob
import io
import math
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO)

from shared.coordinates import follower_spot  # noqa: E402
from shared.gust_log import FILES, read  # noqa: E402
from shared.settings import SettingWrong  # noqa: E402
from sim.pretend_boards import PretendArduino, PretendPico  # noqa: E402
from sim.pretend_paths import spot_on_path  # noqa: E402
from sim.run_gust import main, run_gust, sim_settings  # noqa: E402
from sim.wind import FanWall  # noqa: E402
from sim.world import World  # noqa: E402


class Run:
    """One pretend gust and its log."""

    def __init__(self, folder, **changes):
        fixed = {name.replace('__', '.'): value for name, value in changes.items()}
        self.settings = sim_settings(fixed)
        self.folder = run_gust(self.settings, folder)
        self.gust = read(self.folder, 'gusts')[0]
        self.events = read(self.folder, 'events')
        self.samples = read(self.folder, 'samples')

    def time(self, name):
        return float(self.gust[name + '_shared_us'])

    def of(self, drone):
        return [row for row in self.samples if row['drone'] == drone]

    def track(self, drone):
        return [(row['x_m'], row['y_m'], row['z_m']) for row in self.of(drone)]

    def wind_starts(self):
        """When the pretend wind sensor first felt the gust."""
        return next(float(row['sensor_time_shared_us']) for row in read(self.folder, 'wind')
                    if float(row['wind_m_s']) > 0.8)

    def off_path_cm(self, drone, start_us, end_us):
        """Average distance along the wind from the commanded spot."""
        off = [100 * abs(float(r['x_m']) - float(r['command_x_m'])) for r in self.of(drone)
               if start_us <= float(r['sender_time_shared_us']) < end_us]
        return sum(off) / len(off)


class FolderTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def do(self, **changes):
        return Run(self.folder, **changes)


class WholeGustTest(FolderTest):

    def test_all_six_tests_with_every_gust_write_a_full_log(self):
        for test in ('T1', 'T2', 'T3', 'T4', 'T5', 'T6'):
            for gust in ('G-med', 'G-fast', 'G-slow', 'G-asym'):
                with self.subTest(test=test, gust=gust):
                    run = self.do(run__test=test, run__gust_type=gust)
                    self.assertEqual((run.gust['valid'], run.gust['simulated']), ('1', '1'))
                    for name, columns in FILES.items():
                        if name == 'wind_raw':      # only a real sensor or rig/ has raw numbers
                            continue
                        rows = read(run.folder, name)
                        self.assertTrue(rows)
                        self.assertEqual(list(rows[0]), columns)
                    warned = run.gust['warning_released_shared_us'] != ''
                    self.assertEqual(warned, test in ('T2', 'T3', 'T5', 'T6'))

    def test_every_path_flies(self):
        for path in ('line', 'circle', 'ellipse', 'helix', 'across'):
            with self.subTest(path):
                run = self.do(run__path=path, run__test='T2')
                self.assertEqual(run.gust['valid'], '1')

    def test_log_covers_the_whole_window(self):
        run = self.do(run__test='T5')
        start = run.time('flap_switch')
        for drone in ('scout', 'follower'):
            times = [float(r['sender_time_shared_us']) for r in run.of(drone)]
            self.assertLess(times[0], start - 1e6)
            self.assertGreater(times[-1], start + 4e6)

    def test_same_seed_gives_the_same_run(self):
        first, second = self.do(run__test='T5'), self.do(run__test='T5')
        other = self.do(run__test='T5', run__random_seed=2)
        self.assertEqual(first.samples, second.samples)
        self.assertNotEqual(first.gust['wait_s'], other.gust['wait_s'])

    def test_wait_is_in_the_planned_range_and_equal_across_tests(self):
        waits = {self.do(run__test=t, run__random_seed=5).gust['wait_s'] for t in ('T1', 'T2', 'T3')}
        self.assertEqual(len(waits), 1)
        self.assertTrue(8 <= float(waits.pop()) <= 14)

    def test_gust_hits_the_scout_then_the_follower(self):
        run = self.do(run__scout_moves=False)
        start = run.time('flap_switch')
        self.assertGreater(run.wind_starts(), start)
        calm = run.off_path_cm('follower', start - 1e6, start)
        # The follower is still calm when the wind gets to the scout spot.
        early = run.off_path_cm('follower', run.wind_starts(), run.wind_starts() + 2e5)
        blown = run.off_path_cm('follower', start + 9e5, start + 16e5)
        self.assertLess(early, calm + 0.5)
        self.assertGreater(blown, calm + 1)

    def test_clocks_line_up(self):
        """The Arduino's times come out right even though its counter restarts."""
        run = self.do()
        self.assertAlmostEqual(float(run.gust['flap_opening_ms']), 80, delta=2)
        sent = next(float(e['arrival_time_shared_us']) for e in run.events
                    if e['detail'].startswith('OK,GUST'))
        self.assertAlmostEqual(run.time('flap_command'), sent, delta=5000)

    def test_command_line(self):
        with redirect_stdout(io.StringIO()) as screen:
            main(['--test', 'T5', '--gust', 'G-fast', '--delay', '100', '--out', self.folder])
        self.assertIn('SIMULATED DATA', screen.getvalue())
        self.assertEqual(len(glob.glob(os.path.join(self.folder, '*_SIM-T5_run01', '*.csv'))), len(FILES))

    def test_wrong_choice_writes_nothing(self):
        with self.assertRaises(SettingWrong):
            self.do(run__test='T9')
        self.assertEqual(os.listdir(self.folder), [])


class WarningRulesTest(FolderTest):

    def test_only_reference_tests_send_anything_when_the_flaps_open(self):
        for test in ('T1', 'T2', 'T4', 'T5'):
            run = self.do(run__test=test)
            self.assertFalse([e for e in run.events
                              if e['event'] == 'warning_sent' and e['sender'] == 'computer'])

    def test_hiding_the_flap_switch_changes_nothing_for_the_other_tests(self):
        """Whether the switch time comes early or late must not matter to the drones."""
        for test in ('T1', 'T2', 'T4', 'T5'):
            tracks = [self.do(run__test=test, sim__switch_sent_during_gust=early).track('follower')
                      for early in (False, True)]
            # The extra message uses up one random number, so allow for noise.
            worst = max(abs(float(a[0]) - float(b[0])) for a, b in zip(*tracks))
            self.assertLess(worst, 0.03)

    def test_no_warning_adds_exactly_zero(self):
        plain = self.do(run__test='T1')
        no_lean = self.do(run__test='T1', sim__lean_strength=0.0)
        self.assertEqual(plain.track('follower'), no_lean.track('follower'))

    def test_warning_does_change_the_flight(self):
        lean = self.do(run__test='T2')
        no_lean = self.do(run__test='T2', sim__lean_strength=0.0)
        self.assertNotEqual(lean.track('follower'), no_lean.track('follower'))

    def test_added_delay_is_the_same_for_both_kinds_and_routes(self):
        for test in ('T2', 'T3'):
            for route in ('computer', 'drone_to_drone'):
                for delay in (0, 300, 600):
                    with self.subTest(test=test, route=route, delay=delay):
                        run = self.do(run__test=test, run__warning_route=route,
                                      run__added_delay_ms=delay)
                        held = (run.time('warning_released') - run.time('warning_arrived')) / 1000
                        # The follower looks at its queue every 10 ms.
                        self.assertTrue(delay <= held <= delay + 10, held)

    def test_reference_predicts_flap_switch_plus_travel_time(self):
        run = self.do(run__test='T3', run__path='circle')
        travel = run.settings.get(
            'gusts.%s.travel_time_main_ms' % run.settings.get('run.gust_type')) * 1000
        # The follower is not exactly at its center spot, so its x shifts the time.
        released = run.time('warning_released')
        x = next(float(r['x_m']) for r in run.of('follower')
                 if float(r['sender_time_shared_us']) >= released - 1000)
        shift = (x - follower_spot(run.settings)[0]) / 2.25 * travel
        self.assertAlmostEqual(run.time('predicted_arrival'),
                               run.time('flap_switch') + travel + shift, delta=25_000)

    def test_first_warning_leaves_before_the_gust_is_over(self):
        run = self.do(run__test='T2', run__gust_type='G-slow')
        sent = [e['detail'] for e in run.events if e['event'] == 'warning_sent']
        self.assertEqual(len(sent), 2)
        self.assertIn('"duration_ms": null', sent[0])
        self.assertIn('"is_update": true', sent[1])

    def test_program_1_1_makes_the_reference_warning_late(self):
        """Version 1.1 only reports the switch when the gust ends."""
        late = self.do(run__test='T3', run__gust_type='G-slow', sim__switch_sent_during_gust=False)
        early = self.do(run__test='T3', run__gust_type='G-slow')
        wait = [r.time('warning_sent') - r.time('flap_switch') for r in (late, early)]
        self.assertGreater(wait[0], 600_000)
        self.assertLess(wait[1], 20_000)


class BrokenThingsTest(FolderTest):

    def test_stuck_flaps_are_thrown_out(self):
        for gust in ('G-fast', 'G-slow'):
            for test in ('T2', 'T3'):
                run = self.do(sim__flaps_stuck=True, run__gust_type=gust, run__test=test)
                self.assertEqual((run.gust['valid'], run.gust['discard_reason']),
                                 ('0', 'flap_switch_missing'))
                self.assertEqual(run.gust['warning_sent_shared_us'], '')

    def test_lost_radio_messages_leave_an_empty_box(self):
        for seed in range(1, 30):
            run = self.do(run__test='T2', sim__radio_loss=0.4, run__random_seed=seed)
            if len([e for e in run.events if e['event'] == 'warning_arrived']) == 0:
                self.assertNotEqual(run.gust['warning_sent_shared_us'], '')
                self.assertEqual(run.gust['warning_released_shared_us'], '')
                return
        self.fail('no run lost its warnings, so this tested nothing')


class WindTest(unittest.TestCase):

    def test_no_wind_before_the_flaps_open(self):
        """The first second once had wind blowing backward."""
        world = World(sim_settings(), 1)
        wall = FanWall(world)
        for fan in wall.percent:
            wall.set_fan(*fan, 60)
        self.assertEqual([wall.wind_at(d, 1.0) for d in (0, 0.75, 2.25)], [0, 0, 0])

    def open_wall(self, **changes):
        world = World(sim_settings({k.replace('__', '.'): v for k, v in changes.items()}), 1)
        wall = FanWall(world)
        for fan in wall.percent:
            wall.set_fan(*fan, 60)
        wall.move_flaps(1)
        return wall

    def feel(self, wall, from_flaps, z, y=0.0):
        """Average downwind speed, and how much it varies as a share of that, over 10 s."""
        speeds = []
        for n in range(400):
            wall.world.now_us = 60_000_000 + n * 25_000
            speeds.append(wall.wind_at(from_flaps, z, y))
        average = sum(speeds) / len(speeds)
        return average, math.sqrt(sum((s - average) ** 2 for s in speeds) / len(speeds)) / average

    def test_wind_spreads_and_gets_rough_at_the_edges(self):
        wall = self.open_wall()
        middle = wall.world.settings.get('fans.center_height_m')
        near, near_rough = self.feel(wall, 0.75, middle)
        far, _ = self.feel(wall, 2.25, middle)
        edge, edge_rough = self.feel(wall, 0.75, middle, 0.49)
        self.assertGreater(near, far)
        self.assertGreater(near, 1.5 * edge)
        self.assertGreater(edge_rough, 2 * near_rough)
        self.assertLess(near_rough, 0.10)
        # Outside the fans there is almost nothing close by, and a little farther away.
        self.assertGreater(self.feel(wall, 2.25, middle, 0.8)[0],
                           self.feel(wall, 0.75, middle, 0.8)[0])

    def test_same_seed_gives_the_same_rough_wind(self):
        one, two = self.open_wall(), self.open_wall()
        other = self.open_wall(run__random_seed=2)
        self.assertEqual(self.feel(one, 2, 1.2), self.feel(two, 2, 1.2))
        self.assertNotEqual(self.feel(one, 2, 1.2), self.feel(other, 2, 1.2))


class BoardsTest(unittest.TestCase):

    def setUp(self):
        self.world = World(sim_settings(), 1)
        self.wall = FanWall(self.world)
        self.said = []

    def ask(self, board, line, wait_ms=20):
        self.said.clear()
        board.receive(line)
        self.world.run_for(wait_ms * 1000)
        return list(self.said)

    def test_arduino_answers_like_the_real_program(self):
        board = PretendArduino(self.world, self.wall, self.said.append)
        for line, reply in (('f 30', 'OK,FAN,30'), ('f 101', 'ERR,RANGE'),
                            ('f', 'ERR,MISSING_VALUE'), ('f x', 'ERR,BAD_NUMBER'),
                            ('q', 'ERR,UNKNOWN_COMMAND'), ('s 1', 'ERR,UNEXPECTED_VALUE'),
                            ('w 1', 'OK,WIND,1'), ('w 0', 'OK,WIND,0'), ('w 2', 'ERR,RANGE'),
                            ('g 49', 'ERR,RANGE'), ('g 2001', 'ERR,RANGE'), ('x', 'OK,STOP')):
            self.assertIn(reply, self.ask(board, line))
        self.assertIn('OK,GUST,1,300', self.ask(board, 'g 300', 150))
        self.assertIn('ERR,BUSY', self.ask(board, 'g 300'))
        said = self.ask(board, 'x', 200)
        self.assertEqual(said[0], 'OK,STOP')
        self.assertRegex(said[1], r'^GUST,1,300,\d+,\d+,\d+$')
        self.assertRegex(self.ask(board, 'o', 200)[1], r'^EVT,SWITCH,\d+$')
        self.assertIn('ERR,FLAPS_OPEN', self.ask(board, 'g 300'))
        self.ask(board, 'c', 10)
        self.ask(board, 'o', 10)
        self.ask(board, 'c', 200)
        self.assertEqual(self.wall.flaps_open(self.world.now_us), 0)

    def test_every_reply_exists_in_the_real_program(self):
        with open(os.path.join(REPO, 'sim', 'pretend_boards.py')) as f:
            arduino = f.read().split('class PretendArduino')[1].split('class PretendPico')[0]
        with open(os.path.join(REPO, 'firmware/rig_controller/rig_controller.ino')) as f:
            real = f.read()
        replies = re.findall(r"'((?:OK|ERR|EVT|GUST|FAULT|STATUS|INFO),[A-Z_]*(?:[^'%]*))", arduino)
        self.assertGreater(len(replies), 12)
        for reply in replies:
            self.assertIn(reply, real)

    def test_pico_stops_its_fans_if_the_computer_goes_quiet(self):
        pico = PretendPico(self.world, self.wall, [(1, 1), (1, 2)], self.said.append)
        self.assertIn('OK,FAN,R1C1,40', self.ask(pico, 'f R1C1 40'))
        self.assertIn('ERR,RANGE', self.ask(pico, 'f R2C1 40'))   # not one of its fans
        for _ in range(8):
            self.assertEqual(self.ask(pico, 'k', 250), [])
        self.assertEqual(self.wall.percent[1, 1], 40)
        self.assertEqual(self.ask(pico, 'k', 1100), ['FAULT,QUIET'])
        self.assertEqual(self.wall.percent[1, 1], 0)

    def test_pico_stop(self):
        pico = PretendPico(self.world, self.wall, [(1, 1)], self.said.append)
        self.ask(pico, 'f R1C1 40')
        self.assertIn('OK,STOP', self.ask(pico, 'x'))
        self.assertEqual(self.wall.percent[1, 1], 0)

    def test_paths_have_the_right_size_and_speed(self):
        for path, size in (('line', (0.6, 0, 0)), ('circle', (0.25, 0.25, 0)),
                           ('ellipse', (0.4, 0.2, 0)), ('across', (0, 0.6, 0)), ('helix', (0.25, 0.25, 0.3))):
            settings = sim_settings({'run.path': path})
            spots = [spot_on_path(settings, (1.5, 0, 1.2), i / 100) for i in range(3000)]
            self.assertAlmostEqual(max(z for _, _, z in spots), 1.2, delta=0.005)
            for axis, wanted in zip(zip(*spots), size):
                self.assertAlmostEqual(max(axis) - min(axis), wanted, delta=0.005)
            steps = [sum((b - a) ** 2 for a, b in zip(p, q)) ** 0.5 for p, q in zip(spots, spots[1:])]
            self.assertLess(max(steps), 0.3 / 100 * 1.3)


class SafetyTest(unittest.TestCase):

    def test_shared_and_sim_can_not_reach_hardware(self):
        files = glob.glob(os.path.join(REPO, 'shared', '*.py')) + glob.glob(
            os.path.join(REPO, 'sim', '*.py'))
        self.assertGreater(len(files), 8)
        for file in files:
            with open(file) as f:
                self.assertNotRegex(f.read(), r'(?m)^\s*(import|from)\s+(cflib|serial|usb|socket)')


if __name__ == '__main__':
    unittest.main()
