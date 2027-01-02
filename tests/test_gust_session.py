"""Whole pretend sessions: fan wall, both drones, warning and controller. Nothing moves."""

import contextlib
import io
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from flight import gust_session  # noqa: E402
from rig.boards import ARDUINO  # noqa: E402
from rig.plan import GustPlan  # noqa: E402
from rig.pretend import sim_settings  # noqa: E402
from shared.gust_log import read  # noqa: E402
from shared.settings import SettingUnknown, SettingWrong, load  # noqa: E402
from shared.warning import unpack  # noqa: E402
from warning.gust_watch import GustWatch  # noqa: E402

APPROVED = {'flight.phase_0_page_approved': True, 'wind_sensor.kind': 'rev_p'}


class SessionCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        with contextlib.redirect_stdout(io.StringIO()):
            cls.fitted = gust_session.pretend_fitted(folder.name)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def plan(self, *gusts, used_for='pretend'):
        """gusts: (test, gust type, delay), or with the spacing after that."""
        file = os.path.join(self.folder, 'plan%d.json' % len(os.listdir(self.folder)))
        return GustPlan.create(file, {
            'kind': 'main', 'used_for': used_for, 'random_seed': 3, 'blocks': 1,
            'gusts': [{'planned_number': n, 'block_number': 1, 'test': g[0], 'gust_type': g[1],
                       'added_delay_ms': g[2], 'spacing': (*g, 'main')[3]}
                      for n, g in enumerate(gusts, 1)]})

    def fly(self, plan, gusts, changes=None, break_it=None):
        self.said = io.StringIO()
        with contextlib.redirect_stdout(self.said):
            ended, self.log, self.pretend, self.links = gust_session.pretend_flight(
                sim_settings(APPROVED | (changes or {})), plan, self.folder, gusts, self.fitted,
                break_it=break_it)
        self.reason, self.missing, self.runner, self.flight = ended
        return read(self.log.folder, 'gusts')

    def events(self, name):
        return [e for e in read(self.log.folder, 'events') if e['event'] == name]

    def check_safe(self, landed=('scout', 'follower')):
        """Fans off, flaps closed, and the drones came down gently."""
        self.assertEqual(self.missing, [])
        self.assertEqual(self.pretend.wall.running(), 0)
        self.assertFalse(self.pretend.flaps_open())
        for role in landed:
            self.assertTrue(self.links[role].landed_softly)
            self.assertIsNone(self.links[role].dropped_from)


class WholeSessionTests(SessionCase):
    def test_every_test_on_both_routes(self):
        tests = [('T1', 'G-fast', 0), ('T2', 'G-fast', 0), ('T3', 'G-slow', 0),
                 ('T4', 'G-fast', 0), ('T5', 'G-fast', 200), ('T6', 'G-asym', 0)]
        for route in ('computer', 'drone_to_drone'):
            with self.subTest(route):
                plan = self.plan(*tests)
                rows = self.fly(plan, 6, {'run.warning_route': route})
                self.assertEqual((self.reason, len(rows)), ('finished', 6))
                self.check_safe()
                self.assertIsNone(plan.next())
                got = {row['test']: row for row in rows}
                for test, row in got.items():
                    self.assertEqual((row['valid'], row['warning_route']), ('1', route))
                    self.assertEqual(row['warning_arrived_shared_us'] == '', test in ('T1', 'T4'))
                    self.assertEqual(row['controller'], 'pid' if test < 'T4' else 'learning')
                held = (float(got['T5']['warning_released_shared_us'])
                        - float(got['T5']['warning_arrived_shared_us']))
                self.assertGreaterEqual(held, 200_000)

    def test_the_log_checker_counts_every_gust(self):
        """From the pretend fans all the way to analysis/, on both routes."""
        from analysis.run_all import check, load_all
        tests = [('T3', 'G-fast', 0), ('T6', 'G-slow', 300), ('T2', 'G-asym', 0),
                 ('T5', 'G-fast', 0), ('T1', 'G-slow', 0)]
        for route in ('computer', 'drone_to_drone'):
            with self.subTest(route), tempfile.TemporaryDirectory() as out:
                self.fly(self.plan(*tests), len(tests), {'run.warning_route': route})
                raw = os.path.join(out, 'raw')
                os.mkdir(os.path.join(out, 'checked'))
                shutil.copytree(self.log.folder, os.path.join(raw, self.log.run_name))
                runs, _, settings = load_all(raw, os.path.join(out, 'checked'))
                with contextlib.redirect_stdout(io.StringIO()):
                    rows, _ = check(runs, settings, os.path.join(out, 'checked'), 'test')
                self.assertEqual([(r['state'], r['details']) for r in rows], [('valid', [])] * 5)

    def test_when_a_reference_warning_was_sent(self):
        for route, hold in (('computer', True), ('drone_to_drone', False)):
            with self.subTest(route):
                row, = self.fly(self.plan(('T3', 'G-fast', 0)), 1, {'run.warning_route': route})
                sent, ready = self.events('warning_sent'), self.events('reference_ready')
                self.assertEqual((len(sent), len(ready)), (2, 2))     # and the gust's length
                self.assertEqual(len(self.events('warning_arrived')), 2)
                made = float(sent[0]['sender_time_shared_us'])
                self.assertAlmostEqual(float(row['warning_sent_shared_us']), made,
                                       delta=501)       # a warning keeps whole ms
                self.assertAlmostEqual(float(ready[0]['sender_time_shared_us']), made,
                                       delta=501)
                held_ms = (float(sent[0]['arrival_time_shared_us']) - made) / 1000
                least = sim_settings().get('warning.radio_hop_ms') if hold else 0
                self.assertTrue(least <= held_ms <= least + 25, held_ms)      # one 20 ms step

    def leans(self, test, gust_type, delay):
        """Flies one gust. Returns its row and [(ms after the gust should arrive, lean)]."""
        seen, real = [], gust_session.FollowerController.command

        def command(controller, spot, speed, now_ms):
            answer = real(controller, spot, speed, now_ms)
            seen.append((now_ms, controller.bracing.lean))
            return answer
        with mock.patch.object(gust_session.FollowerController, 'command', command):
            row, = self.fly(self.plan((test, gust_type, delay)), 1)
        due = float(row['predicted_arrival_shared_us']) / 1000
        return row, [(now - due, lean) for now, lean in seen]

    def test_the_lean_lasts_as_long_as_the_gust_even_if_the_length_comes_late(self):
        """Both warnings and both controllers. The reference warning's second message only comes
        late with an added delay. The scout's always does."""
        for test, delay in (('T2', 0), ('T5', 0), ('T3', 300), ('T6', 300)):
            with self.subTest(test):
                _, leans = self.leans(test, 'G-slow', delay)
                late = self.events('warning_released')[1]
                self.assertEqual(late['detail'], 'the gust already passed')
                self.assertGreater(min(lean for ms, lean in leans if 650 < ms < 780), 2.5)
                self.assertEqual(max(lean for ms, lean in leans if ms > 1350), 0)

    def test_a_first_message_that_comes_too_late_gets_no_lean(self):
        for test in ('T2', 'T5'):
            with self.subTest(test):
                row, leans = self.leans(test, 'G-slow', 600)
                self.assertEqual(len(self.events('warning_released')), 2)
                self.assertGreater(float(row['warning_released_shared_us']),
                                   float(row['predicted_arrival_shared_us']))
                self.assertEqual({lean for _, lean in leans}, {0.0})

    def test_each_gust_starts_with_a_fresh_controller(self):
        made, asked = [], []
        real = gust_session.FollowerController

        def note(settings, fitted, on_event):
            made.append((settings.get('run.test'), fitted is not None))
            controller = real(settings, fitted, on_event)
            command = controller.command
            controller.command = lambda *v, n=len(made): (asked.append(n), command(*v))[1]
            return controller
        with mock.patch.object(gust_session, 'FollowerController', note):
            self.fly(self.plan(('T4', 'G-fast', 0), ('T1', 'G-fast', 0), ('T5', 'G-fast', 0)), 3)
        self.assertEqual(made, [('T4', True), ('T1', False), ('T5', True)])
        self.assertEqual(asked, sorted(asked))          # an old one is never asked again
        self.assertEqual(len(self.events('controller_reset')), 3)

    def test_nothing_tells_the_drones_when_the_flaps_will_open(self):
        """The new controller comes before the random wait starts, not after it."""
        made = []
        real = gust_session.FollowerController

        def note(*values):
            made.append(self.world.now_us)
            return real(*values)

        def look(pretend, links, flight):
            self.world = pretend.world
        with mock.patch.object(gust_session, 'FollowerController', note):
            rows = self.fly(self.plan(('T4', 'G-fast', 0), ('T4', 'G-fast', 0)), 2,
                            break_it=look)
        for when, row in zip(made, rows):
            self.assertGreater(float(row['flap_command_shared_us']) - when,
                               float(row['wait_s']) * 1e6)

    def test_stops_and_goes_on_in_the_next_flight(self):
        plan = self.plan(*[('T1', 'G-fast', 0)] * 4)
        rows = self.fly(plan, 4, {'flight.max_flight_s': 100})
        self.assertIn('no time', self.reason)
        self.check_safe()
        self.assertIsNone(self.flight.stopped_early)
        self.assertTrue(0 < len(rows) < 4)
        rest = self.fly(plan, 4)
        self.assertEqual(len(rows) + len(rest), 4)
        self.assertIsNone(plan.next())

    def test_other_reasons_to_end_a_flight(self):
        self.fly(self.plan(('T1', 'G-fast', 0), ('T1', 'G-fast', 0, 'near')), 2)
        self.assertIn('other spacing', self.reason)
        self.check_safe()
        self.assertEqual(self.runner.good, 1)
        self.fly(self.plan(('T1', 'G-fast', 0)), 5, {'battery.min_usable_v': 4.11})
        self.assertIn('batteries are too low', self.reason)
        self.check_safe()

    def test_near_spacing(self):
        rows = self.fly(self.plan(('T5', 'G-fast', 0, 'near')), 1)
        self.assertEqual((rows[0]['valid'], float(rows[0]['spacing_m'])), ('1', 0.75))


class TroubleTests(SessionCase):
    def one(self, break_it):
        self.plan_used = self.plan(('T5', 'G-fast', 0), ('T5', 'G-fast', 0))
        return self.fly(self.plan_used, 2, break_it=break_it)

    @staticmethod
    def at(seconds, action):
        """Do something this long after go. The first random wait has begun by 20."""
        def break_it(pretend, links, flight):
            pretend.world.after(seconds * 1e6, lambda: action(pretend, links, flight))
        return break_it

    def test_enter_lands_the_drones_and_stops_the_fans(self):
        fans = []

        def press(pretend, links, flight):
            keys = flight.keys
            flight.keys = lambda: ['\n'] + (setattr(flight, 'keys', keys) or [])
            pretend.world.after(200_000, lambda: fans.append(pretend.wall.running()))
        rows = self.one(self.at(20, press))
        self.assertIn('ENTER', self.reason)
        self.check_safe()
        self.assertEqual(fans, [0])                      # long before the drones were down
        self.assertEqual([r['valid'] for r in rows], ['0'])
        self.assertEqual(self.plan_used.next()['planned_number'], 1)       # it gets flown again

    def test_enter_twice_cuts_both(self):
        def press(pretend, links, flight):
            keys = flight.keys
            flight.keys = lambda: ['\n', '\n'] + (setattr(flight, 'keys', keys) or [])
        self.one(self.at(20, press))
        self.assertIn('MOTORS CUT', self.reason)
        self.assertEqual((self.missing, self.pretend.wall.running()), ([], 0))
        for link in self.links.values():
            self.assertIsNotNone(link.dropped_from)

    def test_ctrl_c_lands_the_drones_and_stops_the_fans(self):
        fans = []

        def press(pretend, links, flight):
            signal.raise_signal(signal.SIGINT)
            pretend.world.after(200_000, lambda: fans.append(pretend.wall.running()))
        rows = self.one(self.at(20, press))
        self.assertIn('pressed Ctrl+C', self.reason)
        self.check_safe()
        self.assertEqual(fans, [0])
        self.assertEqual([r['valid'] for r in rows], ['0'])

    def test_a_second_ctrl_c_cuts_even_while_the_rig_is_stopping(self):
        for gap_s in (0, 0.1, 1):
            with self.subTest(gap_s=gap_s):
                def press(pretend, links, flight):
                    signal.raise_signal(signal.SIGINT)
                    pretend.world.after(gap_s * 1e6,
                                        lambda: signal.raise_signal(signal.SIGINT))
                self.one(self.at(20, press))
                self.assertIn('MOTORS CUT', self.flight.stopped_early)
                self.assertEqual((self.missing, self.pretend.wall.running()), ([], 0))
                for link in self.links.values():
                    self.assertIsNotNone(link.dropped_from)

    def test_a_drone_problem_stops_the_fans(self):
        self.one(self.at(20, lambda p, links, f: setattr(links['follower'], 'battery_v', 3.4)))
        self.assertIn('low battery', self.reason)
        self.check_safe()

    def test_a_fan_wall_problem_lands_the_drones(self):
        self.one(self.at(20, lambda p, links, f: p.unplugged.add(ARDUINO)))
        self.assertIn('stopped answering', self.reason)
        self.assertEqual(self.missing, [ARDUINO])        # so the person is told to cut the power
        for link in self.links.values():
            self.assertTrue(link.landed_softly)

    def test_a_mistake_in_our_code_lands_the_drones(self):
        with mock.patch('rig.session.GustRunner.get_steady', side_effect=ZeroDivisionError), \
                contextlib.redirect_stderr(io.StringIO()):
            self.one(None)
        self.assertIn('mistake in our code', self.reason)
        self.check_safe()

    def test_no_go_no_flight_and_no_fans(self):
        with mock.patch.object(gust_session.PretendKeys, 'asked',
                               lambda keys: keys.lines.append('no\n')):
            rows = self.one(None)
        self.assertEqual((rows, self.pretend.wall.running()), ([], 0))
        self.assertTrue(all(link.modes == [] for link in self.links.values()))

    def test_wrong_settings_on_a_drone_stop_the_takeoff(self):
        real = gust_session.pretend_links

        def change(*values):
            links = real(*values)
            links['follower'].settings_on_board['posCtlPid.xKp'] = 9.0
            return links
        with mock.patch.object(gust_session, 'pretend_links', change):
            rows = self.one(None)
        self.assertEqual(rows, [])
        self.assertIn('NOT FLYING', self.said.getvalue())


class TwoThreadsTests(unittest.TestCase):
    def test_a_reading_waits_while_the_rig_resets_the_controller(self):
        """The rig and the flight run at the same time. Both use the controller."""
        drones = gust_session.GustDrones.__new__(gust_session.GustDrones)
        drones.lock, drones.fields, drones.flight = threading.Lock(), {}, mock.Mock()
        drones.flight.now_us.return_value = 0
        drones.controller, order = mock.Mock(), []
        drones.controller.on_reading = lambda *_: order.append('reading')
        reading = threading.Thread(target=drones._reading, args=(
            'follower', {'sender_time_shared_us': 0}))

        def notes(switch_ms):
            reading.start()
            reading.join(0.1)
            order.append('notes')
            return {'learning_off_reason': None}
        drones.controller.gust_notes = notes
        drones.controller.reset = lambda now_ms: order.append('reset')
        with mock.patch.object(gust_session.GustSide, 'gust_over'):
            drones.gust_over(1, 0)
        reading.join(5)
        self.assertEqual(order, ['notes', 'reset', 'reading'])


class RefusalTests(SessionCase):
    def test_a_plan_keeps_its_purpose(self):
        settings = load()
        for name, fine in (('2027-01-05_Practice-gusts_run01', True),
                           ('2027-01-05_Main-gusts_run01', False)):
            plan = self.plan(('T1', 'G-fast', 0))
            plan.note(1, name, 1, None)
            if fine:
                gust_session.check_same_purpose(settings, plan)
            else:
                with self.assertRaisesRegex(SettingWrong, 'already used'):
                    gust_session.check_same_purpose(settings, plan)

    def test_ctrl_c_before_takeoff_stops_the_rig(self):
        plan = self.plan(('T1', 'G-fast', 0), used_for='flight')
        said = io.StringIO()
        with mock.patch.object(gust_session, 'check_all'), \
                mock.patch.object(gust_session, 'Keyboard'), \
                mock.patch('signal.signal'), \
                mock.patch('flight.radio_drone.start_radio', side_effect=KeyboardInterrupt), \
                mock.patch('rig.boards.Rig.stop_everything', return_value=[]) as stop, \
                contextlib.redirect_stdout(said):
            self.assertEqual(gust_session.real_flight(load(), plan, self.folder, 1), 1)
        stop.assert_called_once()
        self.assertIn('Ctrl+C', said.getvalue())

    def test_real_session_refuses_before_any_port_or_radio(self):
        plan = self.plan(('T1', 'G-fast', 0), used_for='flight')
        with mock.patch('rig.real_ports.connect') as ports, \
                mock.patch('flight.radio_drone.start_radio') as radio:
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                self.assertEqual(gust_session.main(['--real', '--plan', plan.file]), 1)
            self.assertIn('SAFETY HOLD', said.getvalue())
            lifted = load().changed({'fans.full_wall_allowed': True})
            # Even with the hold lifted, the page and the unknown numbers still stop it.
            with self.assertRaises((SettingWrong, SettingUnknown)):
                gust_session.real_flight(lifted, plan, self.folder, 1)
            ports.assert_not_called()
            radio.assert_not_called()

    def test_pretend_and_real_plans_do_not_mix(self):
        with self.assertRaisesRegex(SettingWrong, 'This plan is for'):
            self.fly(self.plan(('T1', 'G-fast', 0), used_for='flight'), 1)

    def test_a_path_that_does_not_fit(self):
        with self.assertRaisesRegex(SettingWrong, "doesn't fit"):
            self.fly(self.plan(('T1', 'G-fast', 0)), 1, {'flight_area.desk_side_y_m': -0.3})

    def real_checks(self, purpose='main', **changes):
        """Every check of a real session, with both safety holds lifted in memory only. Returns
        what stands in for the ports and the radio. It is called only if every check passed."""
        settings = sim_settings(APPROVED | {
            'fans.full_wall_allowed': True, 'run.purpose': purpose,
            'run.scout_battery_id': 'S1', 'run.follower_battery_id': 'F1'} | changes)
        plan = self.plan(('T1', 'G-fast', 0, settings.get('run.spacing')), used_for='flight')
        self.said = io.StringIO()
        with mock.patch.object(gust_session, 'check_ready_to_fly'), \
                mock.patch.object(gust_session, 'with_real_hardware', return_value=0) as opened, \
                contextlib.redirect_stdout(self.said):
            try:
                gust_session.real_flight(settings, plan, self.folder, 1)
            except SettingWrong as why:
                opened.assert_not_called()
                return str(why)
        opened.assert_called_once()
        return 'every check passed'

    def test_a_real_session_refuses_a_path_too_close_to_the_wind_sensor(self):
        fine, refused = 'every check passed', 'of the wind sensor'
        for purpose in ('main', 'calibration'):
            for spacing in ('main', 'near'):
                for path, words in (('line', fine), ('circle', refused), ('ellipse', refused),
                                    ('helix', refused)):
                    with self.subTest(path, purpose=purpose, spacing=spacing):
                        self.assertIn(words, self.real_checks(
                            purpose, **{'run.path': path, 'run.spacing': spacing}))

    def test_a_real_session_waits_for_the_src(self):
        across = {'run.path': 'across', 'run.scout_moves': False}
        for name, changes in (('across', across), ('push', {'analysis.deviation': 'push'}),
                              ('front_speed', {'warning.front_speed_share': 0.6})):
            with self.subTest(name):
                self.assertIn('not allowed yet: ' + name, self.real_checks(**changes))
                self.assertEqual(self.real_checks(**changes | {'src.allowed_changes': [name]}),
                                 'every check passed')

    def test_when_the_wind_sensor_is_out_of_the_way(self):
        fine, circle = 'every check passed', {'run.path': 'circle'}
        # The scout hovers 0.20 m from it, so its edge stays 0.13 m away.
        self.assertEqual(self.real_checks(**circle | {'run.scout_moves': False}), fine)
        # A sensor farther away, or none at all in a practice flight.
        self.assertEqual(self.real_checks(**circle | {'wind.sensor_beside_scout_m': 0.60}), fine)
        self.assertEqual(self.real_checks('practice', **circle | {'wind_sensor.kind': 'none'}),
                         fine)
        # One on its own place counts too, here right on the scout's line.
        self.assertIn('of the wind sensor', self.real_checks(**{'wind_sensor.spot': [1.0, 0, 1.2]}))

    def test_the_distance_to_the_wind_sensor(self):
        for path, gap in (('line', 0.13), ('circle', 0.01), ('ellipse', 0.03), ('helix', 0.01)):
            settings = sim_settings({'run.path': path})
            scout = gust_session.drone_plans(settings)['scout']
            self.assertAlmostEqual(gust_session.sensor_gap_m(settings, scout), gap, delta=0.006)

    def test_a_pretend_session_only_warns_about_the_wind_sensor(self):
        rows = self.fly(self.plan(('T1', 'G-fast', 0)), 1, {'run.path': 'circle'})
        self.assertEqual(len(rows), 1)
        self.assertIn('a real flight would refuse', self.said.getvalue())

    def test_a_finished_plan(self):
        plan = self.plan(('T1', 'G-fast', 0))
        plan.note(1, 'run', 1, None)
        with self.assertRaisesRegex(SettingWrong, 'done'):
            self.fly(plan, 1)

    def test_command_line(self):
        fitted = os.path.join(self.folder, 'fitted')
        os.mkdir(fitted)
        with open(os.path.join(fitted, 'learning.json'), 'w') as f:
            json.dump(self.fitted, f)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(gust_session.main(['--gusts', '1', '--out', self.folder]), 0)


class GustWatchTests(unittest.TestCase):
    def setUp(self):
        self.settings = sim_settings()
        self.limit = self.settings.get('warning.detect_above_m_s')
        self.wait = self.settings.get('warning.watch_before_sending_ms')
        self.watch = GustWatch(self.settings)

    def feel(self, winds, start=1000):
        """One wind per 10 ms. Returns (when, message) for each message."""
        found = []
        for n, wind in enumerate(winds):
            data = self.watch.feel(wind, (1.0, 0.0, 0.7), start + 10 * n)
            if data:
                found.append((start + 10 * n, unpack(data)))
        return found

    def test_one_gust_makes_a_warning_and_then_its_length(self):
        high = self.limit * 2
        steps = int(self.wait / 10) + 20
        sent = self.feel([0.0] * 5 + [high] * steps + [0.0] * 5)
        self.assertEqual(len(sent), 2)
        (when, first), (_, second) = sent
        self.assertEqual((first.hit_time_ms, first.is_update), (1050, False))
        self.assertGreaterEqual(when, 1050 + self.wait)
        self.assertTrue(second.is_update)
        self.assertAlmostEqual(second.duration_ms, 10 * steps)
        self.assertEqual(first.gust_number, second.gust_number)

    def test_a_slower_front_changes_the_speed_but_not_the_strength(self):
        self.watch = GustWatch(self.settings.changed({'warning.front_speed_share': 0.6}))
        for _, sent in self.feel([2.0] * 40 + [0.0]):
            self.assertAlmostEqual(sent.strength_m_s, 2.0)
            self.assertAlmostEqual(sent.travel_speed_m_s, 1.2)

    def test_noise_does_not_warn(self):
        self.assertEqual(self.feel([self.limit * 0.9] * 100), [])
        self.assertEqual(self.feel([self.limit * 1.1, 0.0] * 50, 5000), [])

    def test_a_dip_does_not_end_the_gust(self):
        high = self.limit * 2
        sent = self.feel([high] * 40 + [self.limit * 0.6] * 3 + [high] * 40)
        self.assertEqual(len(sent), 1)

    def test_no_trusted_wind_changes_nothing(self):
        self.assertEqual(self.feel([None, float('nan')] * 20), [])


if __name__ == '__main__':
    unittest.main()
