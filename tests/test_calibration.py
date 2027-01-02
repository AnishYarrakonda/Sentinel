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

from analysis import controller_recordings  # noqa: E402
from analysis import phase0 as answers  # noqa: E402
from analysis import run_all  # noqa: E402
from analysis.logs import load_run  # noqa: E402
from control.follower import FollowerController  # noqa: E402
from estimator.recordings import load_recordings  # noqa: E402
from flight import fly_path, phase0  # noqa: E402
from flight.steps import step_plans  # noqa: E402
from rig import gust_map  # noqa: E402
from rig.boards import ARDUINO  # noqa: E402
from rig.plan import OneKind  # noqa: E402
from rig.pretend import PretendRig, sim_settings  # noqa: E402
from rig.wind_map import pretend_map  # noqa: E402
from shared.gust_log import read  # noqa: E402
from shared.settings import SettingUnknown, SettingWrong, load  # noqa: E402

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

    def real_main(self, what, hardware, path='line', **changes):
        """The real command with every safety hold lifted in memory only. hardware stands in for
        everything that opens a port or the radio, so it is called only if every check passed."""
        ready = sim_settings(READY | {'fans.full_wall_allowed': True,
                                      'phase0_flight.real_scout_recording_allowed': True} | changes)
        more = ['--early', '150'] if what == 'brace' else []
        with mock.patch.object(phase0, 'load', return_value=ready), \
                mock.patch.object(phase0, 'with_real_hardware', side_effect=hardware) as opened:
            code = self.quiet(phase0.main, [what, '--path', path, '--percent', '60', '--gusts',
                                            '1', '--battery', 'B1', '--out', self.folder,
                                            '--real', *more])
        return code, opened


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
        rows = [dict(gust_type=gust, fan_percent=60, from_flaps_m=far, y_m=0.0,
                     z_m=1.20, gusts=20, travel_ms=ms, peak_m_s=2.0) for gust, far, ms in
                (('G-fast', 2.25, 900.4), ('G-slow', 2.25, 960), ('G-fast', 1.50, 600))]
        found = {s['setting']: s['value']
                 for s in answers.suggested_settings(rows, None, [], load())}
        self.assertEqual({n: v for n, v in found.items() if 'travel' in n},
                         {'gusts.G-fast.travel_time_main_ms': 900,
                          'gusts.G-slow.travel_time_main_ms': 960,
                          'gusts.G-fast.travel_time_near_ms': 600})
        load().changed(found)        # stops if a suggested name isn't a real setting
        # Gusts recorded at two fan speeds are never averaged. Only the test wind counts.
        rows += [r | {'fan_percent': 40, 'travel_ms': 1300} for r in rows]
        self.assertEqual(answers.suggested_settings(rows, None, [], load()), [])
        self.assertEqual(found, {s['setting']: s['value'] for s in answers.suggested_settings(
            rows, None, [], load(), 60)})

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
            for what in ('path', 'battery', 'lean', 'spread', 'brace', 'scout'):
                code = self.quiet(phase0.main, [what, '--path', 'circle', '--percent', '60',
                                                '--battery', 'B1', '--real'])
                self.assertEqual(code, 1)
                self.assertRegex(self.said.getvalue(), 'SAFETY HOLD|calibration run')

    def test_every_real_gust_flight_passes_its_checks(self):
        for what in phase0.GUSTS:
            with self.subTest(what):
                code, opened = self.real_main(what, lambda *_: 0)
                self.assertEqual(code, 0, self.said.getvalue())
                opened.assert_called_once()
                self.assertEqual(opened.call_args.args[1], phase0.roles_for(what))

    def test_either_safety_hold_stops_every_real_gust_flight(self):
        for what in phase0.GUSTS:
            for hold, words in (('fans.full_wall_allowed', 'SAFETY HOLD'),
                                ('flight.phase_0_page_approved', 'not approved')):
                with self.subTest(what, hold=hold):
                    code, opened = self.real_main(what, AssertionError, **{hold: False})
                    self.assertEqual(code, 1)
                    self.assertIn(words, self.said.getvalue())
                    opened.assert_not_called()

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


class StepsTest(Case):
    """Recording (a) of item 13: 5 cm steps in still air."""

    def go(self, *words):
        return self.quiet(fly_path.main, ['--pretend', '--phase0', 'steps', '--out', self.folder,
                                          *words])

    def test_the_log_shows_the_delay_from_command_to_lean(self):
        self.assertEqual(self.go(), 0)
        name, = os.listdir(self.folder)
        run = load_run(os.path.join(self.folder, name))
        self.assertEqual((answers.kind(run), run.gusts), ('steps', []))
        steps = [e for e in run.events if e['event'] == 'step_sent']
        self.assertEqual([e['detail'] for e in steps], ['-0.050 m', '+0.050 m'] * 10)
        rows = [r for r in read(run.folder, 'samples') if r['command_x_m']]
        t, asked, real = (np.array([float(r[c]) for r in rows]) for c in (
            'sender_time_shared_us', 'command_pitch_deg', 'pitch_deg'))
        for step in steps:
            sent, way = float(step['sender_time_shared_us']), float(step['detail'][:-2]) / 0.05
            after = (t > sent - 20_000) & (t < sent + 500_000)
            first = {name: (t[after][np.argmax(way * lean[after] > 1)] - sent) / 1000
                     for name, lean in (('asked', asked), ('real', real))}
            self.assertLess(first['asked'], 30)          # the pretend radio takes 2 to 5 ms
            self.assertGreater(first['real'], first['asked'])    # the pretend drone leans slowly
            self.assertLess(first['real'], 100)
        # 5 cm asks for 2.5 degrees. Aiming ahead of the jump would ask for far more.
        self.assertLess(max(abs(asked)), 2.6)
        # The analysis reads the same thing from this log.
        delays = controller_recordings.step_delays([run], sim_settings())
        self.assertEqual([r['why_not'] for r in delays], [''] * 20)
        for row in delays:
            self.assertLess(0, row['to_command_ms'])
            self.assertLess(row['to_command_ms'], row['to_lean_ms'])
            self.assertLess(row['to_lean_ms'], 100)

    def test_the_jump_is_not_taken_for_speed(self):
        plan = step_plans(sim_settings(), 2)['follower']
        home, hold = plan.center, sim_settings().get('phase0_flight.step_hold_s')
        jump = plan.path_start_s + hold
        self.assertEqual(plan.spot(jump - 0.001), home)
        self.assertAlmostEqual(home[0] - plan.spot(jump + 0.001)[0], 0.05)
        self.assertEqual(plan.speed(jump), (0.0, 0.0, 0.0))
        self.assertEqual(plan.spot(plan.path_end_s - 0.001), home)      # it ends where it began
        self.assertAlmostEqual(plan.path_end_s - plan.path_start_s, 5 * hold)

    def test_a_big_jump_and_wrong_words_refuse(self):
        with self.assertRaisesRegex(SettingWrong, 'looks like drift'):
            step_plans(sim_settings({'phase0_flight.step_m': 0.20}), 10)
        for words in (['--path', 'circle'], ['--drones', 'both'], ['--laps', '3']):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.go(*words)
        self.assertEqual(os.listdir(self.folder), [])

    def test_a_real_one_refuses_before_the_radio(self):
        with mock.patch.object(fly_path, 'real_links', side_effect=AssertionError):
            self.assertEqual(self.quiet(fly_path.main, ['--phase0', 'steps', '--follower-battery',
                                                        'B1', '--out', self.folder]), 1)
        self.assertIn('not approved', self.said.getvalue())


class BraceTest(Case):
    """Recording (b) of item 13: the warning lean goes up in small steps."""
    READY = READY | {'run.test': 'T3', 'phase0_flight.brace_leans_deg': [0, 2, 5]}

    def test_the_lean_goes_up_from_zero(self):
        settings, leans = sim_settings(self.READY), {}
        plan = phase0.gust_plan(settings, 'brace', 2, 'pretend')
        phase0.check_gusts(settings, plan, 'brace', True)
        command = FollowerController.command

        def watch(controller, *values):
            sent = command(controller, *values)
            at = round(controller.bracing.per_wind
                       * settings.get('gusts.G-med.reference_strength_m_s'), 6)
            leans.setdefault(at, set()).add(round(controller.extra_lean[0], 6))
            return sent
        with mock.patch.object(FollowerController, 'command', watch):
            ended, log, _, links = self.quiet(phase0.pretend_run, settings, 'brace', self.folder,
                                              5, plan, None, 6)
        self.assertEqual(list(links), ['follower'])
        self.assertEqual(ended[2].good, 6)
        self.assertEqual(list(leans), [0, 2, 5])
        self.assertEqual([min(seen) for seen in leans.values()], [0, -2, -5])
        self.assertEqual({max(seen) for seen in leans.values()}, {0})
        run = load_run(log.folder)
        self.assertEqual({(g['test'], g['gust_type'], g['valid']) for g in run.gusts},
                         {('T3', 'G-med', '1')})
        self.assertTrue(all(g['warning_released_shared_us'] for g in run.gusts))
        chosen = [e['detail'] for e in run.events if e['event'] == 'lean_chosen']
        self.assertEqual(chosen, ['%d degrees, starting 150 ms early' % lean
                                  for lean in (0, 0, 2, 2, 5, 5)])
        self.assertIn('Warning lean 5 degrees: asked for up to', self.said.getvalue())
        rows = run_all.decide([run], settings)
        self.assertEqual([r['state'] for r in rows], ['valid'] * 6)
        self.assertEqual(run.problems, [])
        table, _ = controller_recordings.brace_leans(
            [run_all.measured(r, settings) for r in rows], settings)
        self.assertEqual([(m['warning_lean_deg'], m['gusts'], m['warning_too_late'],
                           m['start_early_ms']) for m in table],
                         [(0, 2, 0, 150), (2, 2, 0, 150), (5, 2, 0, 150)])

    def test_it_goes_on_where_the_last_flight_stopped(self):
        plan = phase0.gust_plan(sim_settings(self.READY), 'brace', 5, 'pretend', done=7)
        self.assertEqual(plan.next()['warning_lean_deg'], 2)
        self.assertEqual(len(plan.gusts), 15)
        with self.assertRaisesRegex(SettingWrong, '--done'):
            phase0.gust_plan(sim_settings(self.READY), 'brace', 5, 'pretend', done=15)

    def test_leans_that_are_not_small_steps_up_from_zero_refuse(self):
        for leans in ([], [1, 2], [0, 2, 1], [0, 2, 2], [0, 6]):
            with self.assertRaisesRegex(SettingWrong, 'brace_leans_deg'):
                phase0.gust_plan(sim_settings({'phase0_flight.brace_leans_deg': leans}), 'brace',
                                 1, 'pretend')

    def test_unknown_numbers_and_the_other_route_refuse(self):
        for name in ('warning_response.start_early_ms', 'gusts.G-med.reference_strength_m_s',
                     'gusts.G-med.travel_time_main_ms'):
            settings = sim_settings(self.READY | {name: 'unknown: Phase 0'})
            plan = phase0.gust_plan(settings, 'brace', 1, 'pretend')
            with self.assertRaises(SettingUnknown):
                phase0.check_gusts(settings, plan, 'brace', True)
        settings = sim_settings(self.READY | {'run.warning_route': 'drone_to_drone'})
        with self.assertRaisesRegex(SettingWrong, 'flies alone'):
            phase0.check_recording(settings, 'brace', True)

    def test_it_never_goes_on_by_itself_after_an_early_landing(self):
        def push(pretend, links, flight):
            pretend.world.every(100_000, lambda: links['follower'].push.__setitem__(
                1, 6.0 if pretend.flaps_open() else 0.0))
        fly, flights = phase0.pretend_run, []

        def pushed(settings, what, out, laps, plan, break_it, gusts):
            flights.append(what)
            return fly(settings, what, out, laps, plan, push, gusts)
        with mock.patch.object(phase0, 'pretend_run', pushed):
            self.assertEqual(self.quiet(phase0.main, ['brace', '--path', 'circle', '--gusts', '1',
                                                      '--out', self.folder]), 1)
        self.assertEqual(len(flights), 1)
        self.assertIn('do not go on', self.said.getvalue())


class MovingScoutTest(Case):
    """Recording (c) of item 13: the scout on its path, beside the wind sensor."""

    def test_the_scout_flies_alone_and_the_wind_is_there_to_compare(self):
        settings = sim_settings(READY | {'run.path': 'line', 'run.scout_battery_id': 'S1',
                                         'run.follower_battery_id': 'not flying'})
        plan = phase0.gust_plan(settings, 'scout', 2, 'pretend')
        ended, log, _, links = self.quiet(phase0.pretend_run, settings, 'scout', self.folder, 5,
                                          plan, None, 2)
        self.assertEqual(list(links), ['scout'])
        self.assertTrue(links['scout'].landed_softly)
        self.assertEqual(ended[2].good, 2)
        run = load_run(log.folder)
        self.assertEqual({drone for _, drone in run.samples}, {'scout'})
        self.assertEqual(run_all.decide([run], settings), [])
        self.assertEqual(run.problems, [])
        for row in controller_recordings.scout_wind([run], settings):
            self.assertEqual(row['why_not'], '')
            # The pretend estimate is the true wind where the scout is, plus noise. So it only
            # looks wrong because the scout meets the gust somewhere else than the sensor.
            self.assertGreater(row['estimate_later_by_ms'] * row['scout_downwind_of_sensor_m'], 0)
            self.assertLess(row['error_lined_up_m_s'], 0.2)
            self.assertLess(row['error_lined_up_m_s'], row['error_m_s'])
        for recording in load_recordings([log.folder], 'scout'):
            self.assertGreater(np.ptp(recording.wind), 1)              # the sensor felt the gust
        rows = [r for r in read(log.folder, 'samples') if r['gust_number'] == '1']
        self.assertGreater(np.ptp([float(r['command_x_m']) for r in rows]), 0.5)    # it moved
        self.assertGreater(max(float(r['wind_estimate_m_s']) for r in rows), 1)

    def test_the_scouts_own_rules_still_count(self):
        def blind(pretend, links, flight):
            def look():
                links['scout'].silent = pretend.flaps_open()
            pretend.world.every(10_000, look)
        settings = sim_settings(READY)
        plan = phase0.gust_plan(settings, 'scout', 1, 'pretend')
        _, log, _, _ = self.quiet(phase0.pretend_run, settings, 'scout', self.folder, 5, plan,
                                  blind, 1)
        self.assertEqual(read(log.folder, 'gusts')[0]['discard_reason'], 'radio_packet_lost')

    def test_the_line_across_the_wind_waits_for_the_src(self):
        for what in ('path', 'spread'):
            code, opened = self.real_main(what, lambda *parts: 0, path='across')
            self.assertEqual(code, 1)
            self.assertIn('not allowed yet: across', self.said.getvalue())
            opened.assert_not_called()
            code, opened = self.real_main(what, lambda *parts: 0, path='across',
                                          **{'src.allowed_changes': ['across']})
            self.assertEqual(code, 0, self.said.getvalue())

    def test_a_path_too_close_to_the_sensor_refuses_for_real(self):
        for path in ('circle', 'ellipse', 'helix'):
            with self.subTest(path):
                code, opened = self.real_main('scout', AssertionError, path=path)
                self.assertEqual(code, 1)
                self.assertIn('of the wind sensor', self.said.getvalue())
                opened.assert_not_called()
                # A pretend flight only says so.
                settings = sim_settings(READY | {'run.path': path})
                self.quiet(phase0.check_gusts, settings,
                           phase0.gust_plan(settings, 'scout', 1, 'pretend'), 'scout', True)
                self.assertEqual(self.said.getvalue().count('WARNING'), 1)
        with self.assertRaisesRegex(SettingWrong, 'beside_scout'):
            phase0.check_recording(sim_settings({'wind_sensor.spot': [2.25, 0.0, 1.2]}), 'scout',
                                   True)

    def test_no_real_scout_recording_until_the_sensors_spot_is_settled(self):
        hold = 'phase0_flight.real_scout_recording_allowed'
        self.assertIs(load().get(hold), False)
        for path in phase0.PATHS:
            for value in (False, 'yes'):            # only a real true lifts it
                with self.subTest(path, value=value):
                    code, opened = self.real_main('scout', AssertionError, path=path,
                                                  **{hold: value})
                    self.assertEqual(code, 1)
                    self.assertIn('TD123', self.said.getvalue())
                    opened.assert_not_called()
        # It stops nothing else: not the other recordings, and not a pretend one.
        code, opened = self.real_main('spread', lambda *_: 0, **{hold: False})
        self.assertEqual(code, 0, self.said.getvalue())
        opened.assert_called_once()
        phase0.check_recording(sim_settings({hold: False}), 'scout', True)

    def test_the_follower_alone_may_fly_every_path(self):
        for path in phase0.PATHS:
            with self.subTest(path):
                code, opened = self.real_main('spread', lambda *_: 0, path=path)
                self.assertEqual(code, 0, self.said.getvalue())
                opened.assert_called_once()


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
