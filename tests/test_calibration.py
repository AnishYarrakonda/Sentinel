"""Phase 0 in simulation: gusts at the wind sensor, one drone in the wind, and the whole day."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

import numpy as np  # noqa: E402

from analysis import phase0 as answers  # noqa: E402
from analysis import run_all  # noqa: E402
from analysis.logs import load_run  # noqa: E402
from flight import fly_path, phase0  # noqa: E402
from rig import gust_map  # noqa: E402
from rig.boards import ARDUINO  # noqa: E402
from rig.plan import OneKind  # noqa: E402
from rig.pretend import PretendRig, sim_settings  # noqa: E402
from rig.wind_map import pretend_map  # noqa: E402
from shared.gust_log import read  # noqa: E402
from shared.settings import load  # noqa: E402

READY = {'flight.phase_0_page_approved': True, 'wind_sensor.kind': 'rev_p',
         'run.purpose': 'calibration', 'run.test': 'T1', 'run.gust_type': 'G-med',
         'run.path': 'circle', 'run.scout_battery_id': 'not flying'}


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def quiet(self, function, *args, **more):
        self.said = io.StringIO()
        with contextlib.redirect_stdout(self.said):
            return function(*args, **more)


class GustMapTest(Case):
    def go(self, places, gusts=2, break_it=None, **changes):
        settings = sim_settings(READY | changes)
        self.reason, self.missing, self.next_point, self.pretend, self.log = pretend_map(
            settings, places, self.folder, say=lambda _: None,
            make=lambda *parts: gust_map.GustMap(*parts, gusts=gusts), label='Phase0-travel',
            break_it=break_it)
        return settings

    def test_points_match_the_phase_0_page(self):
        grid, each = gust_map.points(load(), 'grid')
        self.assertEqual((len(set(grid)), each), (15, 10))         # 150 gusts
        self.assertEqual({p[0] for p in grid}, {2.25})
        travel, each = gust_map.points(load(), 'travel')
        self.assertEqual((len(set(travel)), each), (7, 20))        # 140 gusts
        self.assertEqual(travel[0], (0.75, 0.0, 0.90))

    def test_the_analysis_finds_the_travel_times(self):
        settings = self.go([(0.75, 0.0, 1.20), (2.25, 0.0, 1.20)], gusts=3)
        self.assertEqual((self.reason, self.missing), ('finished', []))
        run = load_run(self.log)
        self.assertEqual(answers.kind(run), 'travel')
        near, far = answers.travel_times([run], settings)
        self.assertEqual((near['gusts'], far['gusts']), (3, 3))
        self.assertAlmostEqual(far['travel_ms'] - near['travel_ms'],
                               1000 * 1.5 / settings.get('sim.front_speed_m_s'), delta=15)

    def test_spots_side_by_side_are_not_mixed(self):
        settings = self.go([(2.25, y, 1.20) for y in (-0.4, 0.0, 0.4)])
        rows = answers.travel_times([load_run(self.log)], settings)
        self.assertEqual([(r['y_m'], r['gusts']) for r in rows], [(-0.4, 2), (0.0, 2), (0.4, 2)])
        suggested = answers.suggested_settings(rows, None, [], settings)
        names = [s['setting'] for s in suggested]
        self.assertEqual(names.count('gusts.G-med.travel_time_main_ms'), 1)

    def test_each_gust_type_gets_its_own_travel_time(self):
        rows = [dict(gust_type=gust, from_flaps_m=far, y_m=0.0, z_m=1.20, gusts=20, travel_ms=ms,
                     peak_m_s=2.0) for gust, far, ms in
                (('G-fast', 2.25, 900.4), ('G-slow', 2.25, 960), ('G-fast', 1.50, 600))]
        found = {s['setting']: s['value']
                 for s in answers.suggested_settings(rows, None, [], load())}
        self.assertEqual({n: v for n, v in found.items() if 'travel' in n},
                         {'gusts.G-fast.travel_time_main_ms': 900,
                          'gusts.G-slow.travel_time_main_ms': 960,
                          'gusts.G-fast.travel_time_near_ms': 600})
        load().changed(found)        # stops if a suggested name isn't a real setting

    def test_a_spot_no_gust_reaches_is_shown(self):
        settings = self.go([(2.25, 0.0, 2.20)])
        row, = answers.travel_times([load_run(self.log)], settings)
        self.assertEqual((row['gusts'], row['gusts_never_felt']), (0, 2))
        self.assertEqual(answers.suggested_settings([row], None, [], settings), [])

    def test_dead_sensor_and_stuck_flaps_end_the_run(self):
        def unplug(pretend):
            pretend.boards[ARDUINO].wind_sensor = 'unplugged'
        self.go([(2.25, 0.0, 1.20)], gusts=9, break_it=unplug)
        self.assertIn('wind sensor gave nothing', self.reason)
        self.assertEqual(self.next_point, 1)
        self.assertEqual(len(read(self.log, 'gusts')), 4)          # two tries of two gusts
        self.go([(2.25, 0.0, 1.20)], gusts=9, **{'sim.flaps_stuck': True})
        self.assertIn('no flap switch time', self.reason)

    def test_fans_are_off_whenever_someone_moves_the_sensor(self):
        settings, seen = sim_settings(READY), []
        rigs = []

        def ask(question, place):
            seen.append((rigs[0].wall.running(), rigs[0].flaps_open()))
            if place:
                rigs[0].boards[ARDUINO].sensor_at = place
            return 'go' if 'Type go' in question else 'off'
        pretend_map(settings, [(0.75, 0.0, 0.9), (2.25, 0.0, 1.2)], self.folder,
                    say=lambda _: None, ask=ask, break_it=rigs.append, label='Phase0-travel',
                    make=lambda *parts: gust_map.GustMap(*parts, gusts=1))
        self.assertEqual(len(seen), 4)
        self.assertEqual({fans for fans, _ in seen}, {0})

    def test_real_boards_refuse(self):
        with mock.patch('rig.real_ports.connect', side_effect=AssertionError('opened a port')):
            with self.assertRaisesRegex(SystemExit, 'SAFETY HOLD'):
                self.quiet(gust_map.main, ['--real', '--points', 'grid', '--percent', '60'])


class OneDroneTest(Case):
    def fly(self, what, break_it=None, laps=2, gusts=2, **changes):
        self.settings = sim_settings(READY | changes)
        plan = None if what == 'path' else OneKind(phase0.GUSTS[what], gusts, 3, 'pretend')
        ended, log, self.pretend, self.links = self.quiet(
            phase0.pretend_run, self.settings, what, self.folder, laps, plan, break_it,
            gusts and gusts * len(phase0.GUSTS.get(what, [1])))
        self.reason, self.missing, self.did, self.flight = ended
        self.assertEqual(self.missing, [])
        self.assertEqual(self.pretend.wall.running(), 0)
        self.assertFalse(self.pretend.flaps_open())
        self.assertTrue(self.links['follower'].landed_softly)
        self.log = log.folder
        return load_run(log.folder)

    def test_only_laps_in_steady_wind_count(self):
        for path in phase0.PATHS:
            run = self.fly('path', **{'run.path': path})
            self.assertEqual((self.reason, self.did), ('finished', 2))
            self.assertEqual(answers.kind(run), 'path')
            when = {e['event']: float(e['sender_time_shared_us']) for e in run.events
                    if e['event'].startswith(('path_', 'counted'))}
            self.assertLess(when['path_start'] + 5e6, when['counted_laps_start'])
            self.assertLessEqual(when['counted_laps_end'], when['path_end'] + 1e5)
            part, = answers.on_path(run, 'follower')
            self.assertEqual(len(answers.laps(part)), 2, path)
            self.assertEqual(run.problems, [])

    def test_still_air_laps_are_all_alike(self):
        for number, path in enumerate(phase0.PATHS, 1):
            self.quiet(fly_path.main, ['--pretend', '--phase0', 'path', '--path', path,
                                       '--laps', '3', '--out', self.folder])
            name = next(n for n in os.listdir(self.folder) if n.endswith('run%02d' % number))
            part, = answers.on_path(load_run(os.path.join(self.folder, name)), 'follower')
            averages = [average for average, _ in answers.laps(part)]
            self.assertEqual(len(averages), 3, path)
            self.assertLess(np.ptp(averages), 0.1, path)     # speeding up made this 1 cm

    def test_more_wind_more_drift(self):
        runs = [self.fly('path', **{'run.fan_percent': percent}) for percent in (40, 80)]
        self.quiet(fly_path.main, ['--pretend', '--phase0', 'path', '--path', 'circle', '--laps',
                                   '2', '--out', self.folder])
        still = next(name for name in os.listdir(self.folder) if name.endswith('run03'))
        self.assertIn('SIM-Phase0-path', still)
        part, = answers.on_path(load_run(os.path.join(self.folder, still)), 'follower')
        self.assertEqual(len(answers.laps(part)), 2)
        rows = answers.drift(runs + [load_run(os.path.join(self.folder, still))], self.settings)
        drift = {r['fan_percent']: r for r in rows}
        self.assertLess(drift[0]['drift_cm'], drift[40]['drift_cm'])
        self.assertLess(drift[40]['drift_cm'], drift[80]['drift_cm'])
        self.assertLess(drift[80]['drift_cm'], drift[80]['peak_drift_cm'])

    def test_a_stopped_flight_is_never_safe(self):
        def push(pretend, links, flight):
            def look():
                if any(e['event'] == 'counted_laps_start' for e in flight.events):
                    links['follower'].push[1] = 0.0 if flight.stopped_early else 6.0
            pretend.world.every(100_000, look)
        run = self.fly('path', push, laps=8)
        self.assertIn('from its spot', self.reason)
        self.assertEqual(self.did, 0)
        self.assertTrue(any(e['event'] == 'stopped_early' for e in run.events))

    def test_pulled_out_cable_lands_the_drone(self):
        def pull(pretend, links, flight):
            pretend.world.every(100_000, lambda: self.pretend_unplug(pretend, flight))
        self.pretend_unplug = lambda pretend, flight: (
            pretend.unplugged.add('pico 2') if pretend.flaps_open() else None)
        settings = sim_settings(READY)
        (reason, missing, _, flight), _, pretend, links = self.quiet(
            phase0.pretend_run, settings, 'path', self.folder, 2, None, pull)
        self.assertIn('pico 2', reason)
        self.assertEqual(missing, ['pico 2'])
        self.assertTrue(links['follower'].landed_softly)

    def test_battery_test_hovers_until_the_battery_is_low(self):
        run = self.fly('battery', gusts=99, **{'flight.max_flight_s': 600})
        self.assertIn('low battery', self.reason)
        rows = answers.battery_gusts([run], self.settings)
        self.assertGreater(len(rows), 12)
        self.assertLess(min(r['battery_v'] for r in rows), 3.7)
        spots = run.samples['3', 'follower']
        self.assertEqual(np.ptp(spots['command_x_m']), 0.0)

    def test_repeat_gusts_start_at_the_same_spot_after_different_waits(self):
        run = self.fly('spread', gusts=5)
        spots, waits = [], []
        for gust in run.gusts:
            waits.append(float(gust['wait_s']))
            drone = run.samples[gust['gust_number'], 'follower']
            at = np.argmin(abs(drone['t_us'] - float(gust['flap_command_shared_us'])))
            spots.append((drone['command_x_m'][at], drone['command_y_m'][at]))
        self.assertLess(np.ptp(spots, axis=0).max(), 0.02)
        self.assertGreater(len({round(w, 1) for w in waits}), 1)
        self.assertTrue(all(8 <= w <= 14 for w in waits), waits)

    def test_a_long_lap_waits_for_the_first_pass(self):
        run = self.fly('spread', gusts=2, **{'run.path': 'helix'})
        self.assertTrue(all(float(g['wait_s']) >= 8 for g in run.gusts))

    def test_lean_check(self):
        run = self.fly('lean', gusts=1)
        self.assertEqual({g['gust_type'] for g in run.gusts}, {'G-fast', 'G-slow', 'G-asym'})
        rows = answers.leans([run], self.settings)
        self.assertEqual({r['use_a_lower_fan_speed'] for r in rows}, {0})
        rows = answers.leans([run], self.settings.changed({'phase0_flight.lean_ok_deg': 1}))
        self.assertEqual({r['use_a_lower_fan_speed'] for r in rows}, {1})

    def test_real_flights_refuse_before_any_port_or_radio(self):
        with mock.patch.object(phase0, 'with_real_hardware', side_effect=AssertionError):
            for what in ('path', 'battery', 'lean', 'spread'):
                code = self.quiet(phase0.main, [what, '--path', 'circle', '--percent', '60',
                                                '--battery', 'B1', '--real'])
                self.assertEqual(code, 1)
                self.assertRegex(self.said.getvalue(), 'SAFETY HOLD|calibration run')

    def test_too_many_laps_refuse(self):
        self.assertEqual(self.quiet(phase0.main, ['path', '--path', 'helix', '--laps', '20',
                                                  '--out', self.folder]), 1)
        self.assertIn('longer than', self.said.getvalue())
        self.assertEqual(os.listdir(self.folder), [])

    def test_order_is_shuffled_and_repeats_with_its_seed(self):
        first = self.quiet(phase0.order, None, 'low', 'all_on', 3, 5)
        self.assertEqual(first, self.quiet(phase0.order, None, 'low', 'all_on', 3, 5))
        self.assertEqual([first.count(path) for path in phase0.PATHS], [3] * 4)
        self.assertNotEqual(first, self.quiet(phase0.order, None, 'low', 'all_on', 3, 6))


class BeforeTheLimitsAreKnownTest(Case):
    def test_repeat_gusts_can_be_analyzed_before_phase_0_gave_the_limits(self):
        settings = sim_settings(READY)
        plan = OneKind(['G-med'], 1, 3, 'pretend')
        _, log, _, _ = self.quiet(phase0.pretend_run, settings, 'spread', self.folder, 5, plan,
                                  None, 1)
        run = load_run(log.folder)
        unknown = settings.changed({name: 'unknown: from Phase 0' for name in (
            'battery.min_usable_v', 'battery.max_usable_v', 'limits.max_pre_gust_wind_m_s')})
        row, = run_all.decide([run], unknown)
        self.assertEqual(row['state'], 'valid')
        self.assertEqual(sum('not known yet' in p.what for p in run.problems), 3)

    def test_slow_wind_at_the_scout_spot_is_found(self):
        settings = sim_settings()
        spot = {'fan_pattern': 'all_on', 'fan_percent': 40, 'from_flaps_m': 0.75, 'y_m': 0.0,
                'z_m': 0.9, 'wind_m_s': 1.5}
        self.assertEqual(answers.wind_at_scout([spot], 40, settings), 1.5)
        self.assertIsNone(answers.wind_at_scout([spot], 60, settings))


class PretendWindTest(unittest.TestCase):
    def test_faster_fans_make_more_wind(self):
        found = []
        for percent in (30, 60):
            pretend = PretendRig(sim_settings({'run.fan_percent': percent}))
            for fan in pretend.wall.percent:
                pretend.wall.set_fan(*fan, percent)
            pretend.wall.move_flaps(1.0)
            pretend.world.run_for(1_000_000)
            felt = []
            for _ in range(200):        # an average, in case the pretend wind swirls
                pretend.world.run_for(50_000)
                felt.append(pretend.wall.wind_at(0.5, 0.95))
            found.append(np.mean(felt))
        self.assertGreater(found[0], 0.5)
        self.assertAlmostEqual(found[1] / found[0], 2, delta=0.3)


if __name__ == '__main__':
    unittest.main()
