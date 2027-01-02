"""Tests for the drone app's real mode, with a stand-in for the radio. Simulation only: none of
this has run on a real drone."""

import collections
import contextlib
import io
import os
import subprocess
import sys
import types
import unittest
import unittest.mock

from drone_app import real, setups
from drone_app.pilot import PAGE_GONE, Pilot
from flight import two_marks
from shared.settings import SettingWrong, load
from tests.stand_in_radio import StandInRadio, switched_on
from tests.test_drone_control_app import MAIN_FOLDER, Page, setup_for


class RealPage(Page):
    """The page and the person, with the app in real mode."""

    def __init__(self, go='go', drone='Drone 2', **changes):
        super().__init__(go)
        self.radio = StandInRadio()
        self.radio.changes = changes
        self.world, self.name = self.radio.world, drone
        self.pilot = Pilot(self.hear, self.keyboard, self.folder.name,
                           clock=lambda: self.world.now_us() / 1e6, radio=self.radio)

    def quietly(self, action, *values):
        with contextlib.redirect_stdout(io.StringIO()) as self.printed:
            return action(*values)

    def connect(self, name=None):
        self.quietly(self.pilot.connect, name or self.name)
        return self.pilot.info['link']

    def wait(self, seconds):
        def looking():
            for _ in range(round(seconds / 0.02)):
                self.world.sleep(0.02)
                self.pilot.watch()
        self.quietly(looking)

    def fly(self, flight='hover', problem='', setup=None):
        if not self.radio.drones:
            self.connect()
        return super().fly(setup=setup or setup_for(flight) | {'drone': self.name})

    @property
    def drone(self):
        return self.radio.drones[-1]


class ConnectTests(unittest.TestCase):
    def test_it_shows_the_drone_before_any_flight(self):
        page = RealPage(station_2_heard=0.2)
        self.assertEqual(page.connect()['state'], 'on')
        page.wait(6)
        rows = {row['name']: row for row in page.frames[-1]['drone']}
        self.assertEqual(rows['Station 1']['value'], '100%')
        self.assertAlmostEqual(int(rows['Station 2']['value'][:-1]), 20, delta=3)
        self.assertEqual({name for name, row in rows.items() if not row['ok']}, {'Station 2'})
        self.assertEqual(page.drone.modes, [])                # nothing was told to fly
        self.assertAlmostEqual(len(page.frames), 60, delta=8)     # about 10 a second

    def test_what_it_shows_when_things_are_wrong(self):
        for changes, name in (({'battery_v': 4.0}, 'Battery'), ({'yaw': -40.0}, 'Turned'),
                              ({'position': [0.3, 0.0, 0.0]}, 'From X 1'),
                              ({'broken': ('x_m',)}, 'From X 1'), ({'landing': None}, 'Landing app')):
            with self.subTest(changes=changes):
                page = RealPage(**changes)
                page.connect()
                page.wait(3)
                self.assertEqual([r['name'] for r in page.frames[-1]['drone'] if not r['ok']], [name])

    def test_no_answer(self):
        page = RealPage()
        page.radio.answers = False
        link = page.connect()
        self.assertEqual(link['state'], 'off')
        self.assertIn('Close the Crazyflie app', link['text'])
        info = page.quietly(page.pilot.one_flight, setup_for('hover'), '')
        self.assertEqual((page.pilot.info['stage'], info), ('blocked', None))
        self.assertIn('Connect Drone 1 first', page.pilot.info['why'])

    def test_one_drone_at_a_time(self):
        page = RealPage()
        page.connect('Drone 1')
        page.connect('Drone 2')
        first, second = page.radio.drones
        self.assertIsNotNone(first.closed_at)
        self.assertIsNone(second.closed_at)
        page.quietly(page.pilot.one_flight, setup_for('hover') | {'drone': 'Drone 1'}, '')
        self.assertIn('Connect Drone 1 first', page.pilot.info['why'])
        self.assertEqual(second.modes, [])
        self.assertEqual(page.connect('Both')['name'], 'Drone 2')      # ignored

    def test_a_lost_or_quiet_link_says_so(self):
        page = RealPage()
        page.connect()
        page.wait(2)
        page.drone.silent = True
        page.wait(2)
        self.assertEqual(page.pilot.info['link']['state'], 'quiet')
        shown = len(page.frames)
        page.wait(1)
        self.assertEqual(len(page.frames), shown)                      # no old numbers
        page.drone.silent = False
        page.wait(1)
        self.assertEqual(page.pilot.info['link']['state'], 'on')
        page.drone.link_open = False
        page.wait(1)
        self.assertEqual(page.pilot.info['link']['state'], 'off')

    def test_a_pretend_app_never_connects(self):
        page = Page()
        page.pilot.connect('Drone 1')
        self.assertIsNone(page.pilot.watcher)
        self.assertEqual(page.pilot.info['link']['state'], 'off')
        self.assertFalse(page.pilot.info['real'])


class SwitchTests(unittest.TestCase):
    def test_the_repo_has_it_off_and_then_nothing_flies(self):
        self.assertIs(load().get('drone_app.real_flights_allowed'), False)
        page = RealPage()
        info = page.fly()
        self.assertEqual(info['stage'], 'blocked')
        bad = [row for row in info['checks'] if not row['ok']]
        self.assertEqual([row['name'] for row in bad], ['Real flights are switched on'])
        self.assertIn('review', bad[0]['fix'])
        self.assertEqual(page.drone.modes, [])
        self.assertIsNone(page.drone.closed_at)         # still connected, to try again

    def test_only_true_counts(self):
        for value in ('true', 1, 'unknown: ask'):
            with switched_on(value):
                try:
                    stage = RealPage().fly()['stage']
                except Exception as why:                # the settings refuse some by themselves
                    self.assertIn('Setting', type(why).__name__)
                else:
                    self.assertEqual(stage, 'blocked')


class RealFlightTests(unittest.TestCase):
    def setUp(self):
        switch = switched_on()
        switch.start()
        self.addCleanup(switch.stop)

    def closed_on_the_floor(self, page):
        height, mode = page.drone.closed_at
        self.assertLess(height, 0.02)
        self.assertEqual(mode, 'off')

    def test_hover_and_trip_from_start_to_landing(self):
        for name in setups.DRONES:
            for flight in setups.MARK_FLIGHTS:
                with self.subTest(name=name, flight=flight):
                    page = RealPage(drone=name)
                    page.connect()
                    page.wait(3)
                    info = page.fly(flight)
                    self.assertEqual(info['result']['title'], 'Flew it all')
                    self.assertTrue(page.drone.landed_softly and page.drone.locked)
                    self.assertLess(page.drone.highest, 0.45)
                    self.closed_on_the_floor(page)
                    self.assertIn('off and on', info['link']['text'])
                    self.assertIn('_Practice-' + flight, os.listdir(page.folder.name)[0])
                    self.assertNotIn('retend', str(info))

    def test_the_same_numbers_as_terminal(self):
        for name in setups.DRONES:
            for flight in setups.MARK_FLIGHTS:
                ready = setups.build({'drone': name, 'flight': flight}, real=True)
                settings = two_marks.choose_settings(False, name)
                theirs = two_marks.make_plan(settings, flight)
                self.assertIs(ready.kind, two_marks.MarksFlight)
                self.assertEqual(ready.plan.end_s, theirs.end_s)
                self.assertEqual(ready.plan.above, theirs.above)
                for limit in ('flight.start_spot_ok_m', 'flight.max_flight_s', 'run.fan_percent',
                              'flight.cut_if_above_ceiling_gap_m', 'battery.min_takeoff_v'):
                    self.assertEqual(ready.settings.get(limit), settings.get(limit))

    def test_no_paths_for_a_real_drone(self):
        self.assertEqual([f['id'] for f in setups.options(load(), True)['flights']], ['hover', 'trip', 'free'])
        for flight in setups.PATHS:
            with self.assertRaises(SettingWrong):
                setups.build(setup_for(flight), real=True)
            self.assertFalse(setups.preview(setup_for(flight), real=True)['ok'])

    def test_only_go_flies(self):
        for word in ('', 'yes', 'GO!', 'go go'):
            page = RealPage(go=word)
            self.assertEqual(page.fly()['stage'], 'blocked')
            self.assertEqual(page.drone.modes, [])

    def test_each_problem_stops_takeoff(self):
        for changes, name in (({'station_2_heard': 0.2}, 'Both base stations are heard'),
                              ({'station_2_heard': 0.4}, 'Both base stations are heard'),
                              ({'battery_v': 4.0}, 'Battery is full enough'),
                              ({'landing': None}, 'Our landing app answers'),
                              ({'position': [0.15, 0.0, 0.0]}, 'On its start spot'),
                              ({'yaw': 40.0}, 'Pointing the right way')):
            with self.subTest(changes=changes):
                page = RealPage(**changes)
                info = page.fly()
                self.assertEqual(info['stage'], 'blocked')
                self.assertEqual([r['name'] for r in info['checks'] if not r['ok']], [name])
                self.assertEqual(page.drone.modes, [])

    def test_stopping(self):
        once, twice, gone, closed = RealPage(), RealPage(), RealPage(), RealPage()
        once.at(4, once.press)
        twice.at(4, twice.press)
        twice.at(4.5, lambda: twice.typed.append('\n'))
        gone.at(3, lambda: setattr(gone, 'alive', False))
        closed.at(3, lambda: closed.typed.append(None))
        for page, words in ((once, 'pressed ENTER'), (twice, 'MOTORS CUT'), (gone, PAGE_GONE),
                            (closed, 'keyboard')):
            with self.subTest(words=words):
                page.fly()
                self.assertIn(words, page.flight.stopped_early)
                self.assertEqual(page.drone.dropped_from is not None, page is twice)

    def test_things_that_break_in_the_air(self):
        def lost_app(page):
            page.drone.landing = None
        for words, breaks in (
                ('stopped sending readings', lambda page: setattr(page.drone, 'radio', False)),
                ('jumped', lambda page: page.drone.position.__setitem__(1, 0.2)),
                ('landing app', lost_app),
                ('program error', lambda page: setattr(page.pilot, 'press_ms', None) or page.press())):
            with self.subTest(words=words):
                page = RealPage()
                page.at(4, lambda: breaks(page))
                page.fly()
                self.assertIn(words, page.flight.stopped_early)
                self.assertIsNone(page.drone.dropped_from)
                self.closed_on_the_floor(page)

    def test_nobody_steers_a_real_drone_yet(self):
        page = RealPage()
        for n in range(20):
            page.at(3 + n / 10, lambda n=n: page.pilot.hear('steer', {'number': n + 1, 'push': [1, 0, 0]}))
        info = page.fly()
        self.assertFalse(page.pilot.plan.steered)
        self.assertFalse(info['can_steer'])
        self.assertLess(abs(page.drone.position[0] - two_marks.MARKS['Drone 2'][0][0]), 0.05)

    def test_it_has_to_connect_again_after_a_flight(self):
        page = RealPage()
        page.fly()
        page.pilot.show(stage='ready')
        page.quietly(page.pilot.one_flight, setup_for('hover') | {'drone': 'Drone 2'}, '')
        self.assertIn('first', page.pilot.info['why'])


class RadioTests(unittest.TestCase):
    def test_without_real_the_radio_code_is_never_loaded(self):
        code = '''
import sys
for name in ("cflib", "flight.radio_drone", "serial"):
    sys.modules[name] = None
import drone_app.real, drone_app.server, drone_app.__main__
print(drone_app.__main__.main(["--real", "--no-browser"]))
'''
        done = subprocess.run([sys.executable, '-c', code], cwd=MAIN_FOLDER, timeout=60,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('radio code is missing', done.stdout)
        self.assertIn('--with-requirements', done.stdout)

    def test_nothing_here_can_reach_the_fans(self):
        for name in ('real.py', 'pilot.py', '__main__.py', 'server.py'):
            with open(os.path.join(MAIN_FOLDER, 'drone_app', name)) as f:
                text = f.read()
            self.assertNotRegex(text, r'(?m)^\s*(from|import) (rig|serial)', name)

    def radio(self, connect):
        radio = object.__new__(real.Radio)
        radio.began, radio.address_for = 0, lambda settings, name: 'radio://' + name
        radio.closed = []
        radio.make = lambda name, address, now_us: types.SimpleNamespace(
            connect=connect, close=lambda: radio.closed.append(name))
        return radio

    def test_connecting_goes_wrong(self):
        settings = two_marks.choose_settings(False, 'Drone 1')
        with self.assertRaisesRegex(real.NoDrone, 'not answering'):
            self.radio(lambda rate: False).connect('Drone 1', settings)

        def breaks(rate):
            raise KeyError('lighthouse.rawAngle0xlh2')
        radio = self.radio(breaks)
        with self.assertRaisesRegex(real.NoDrone, 'KeyError'):
            radio.connect('Drone 1', settings)
        self.assertEqual(radio.closed, ['Drone 1'])

    def test_the_real_link_with_a_stand_in_for_cflib(self):
        """RadioDrone itself: its log groups become the readings the screen shows."""
        try:
            from flight import radio_drone
        except ImportError:
            self.skipTest('needs cflib')

        class Caller:
            def __init__(self):
                self.calls = []

            def add_callback(self, call):
                self.calls.append(call)
        logs, sent = [], []
        cf = types.SimpleNamespace(
            appchannel=types.SimpleNamespace(packet_received=Caller(), send_packet=sent.append),
            add_header_callback=lambda *_: None, log=types.SimpleNamespace(add_config=logs.append),
            link=types.SimpleNamespace(out_queue=types.SimpleNamespace(full=lambda: False)),
            close_link=lambda: None)
        scf = types.SimpleNamespace(cf=cf, is_link_open=lambda: True)
        settings = two_marks.choose_settings(False, 'Drone 2')
        with unittest.mock.patch.object(radio_drone, 'connect_once', lambda address: scf), \
                unittest.mock.patch.object(radio_drone.LogConfig, 'start', lambda self: None):
            radio = self.radio(None)
            radio.make = radio_drone.RadioDrone
            radio.address_for = radio_drone.address_for
            link = radio.connect('Drone 2', settings)
        self.assertTrue(link.address.endswith('E9'))
        clock = [0]
        link.now_us = lambda: clock[0]
        watcher = real.Watcher(link, settings, link.now_us)
        groups = collections.ChainMap({log.name: log for log in logs})
        for n in range(600):
            clock[0] += 10_000
            for name in ('motion', 'motors', 'where'):
                data = {variable: 0 for variable, _ in radio_drone.GROUPS[name]}
                if name == 'where':
                    data |= {'stateEstimate.x': 0.02, 'stateEstimate.y': 0.01, 'pm.vbatMV': 4150}
                if name == 'motors':
                    data |= {'lighthouse.rawAngle0xlh2': 0.1 + n / 1e4}
                groups[name].data_received_cb.call(10 * n, data, None)
            watcher.look()
        rows = {r['name']: r for r in real.rows(settings, 'Drone 2', watcher.reading,
                                                watcher.tracking, False)}
        self.assertEqual(rows['Battery']['value'], '4.15 V')
        self.assertEqual(rows['From X 1']['value'], '0 cm')
        self.assertEqual((rows['Station 1']['value'], rows['Station 2']['value']), ('100%', '0%'))
        self.assertGreater(len(sent), 25)
        self.assertEqual(set(map(bytes, sent)), {watcher.still_here})


if __name__ == '__main__':
    unittest.main()
