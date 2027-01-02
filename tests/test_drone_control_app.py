"""Tests for the drone control app in drone_app/. Pretend drones only, no radio.

What the page itself does with keys and buttons is checked in a real browser by
drone_app/browser_check.js. These tests are about the program behind it.
"""

import contextlib
import http.client
import io
import json
import math
import os
import random
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from drone_app import checks, server, setups
from drone_app.pilot import PAGE_GONE, Pilot
from drone_app.pretend import RealSpeed
from drone_app.server import FILES, HERE, WEB, News, make_server
from drone_app.steering import SteeredPlan
from flight.paths import make_plans
from flight.pretend import PretendTime
from flight.room_check import room_problems
from shared.coordinates import follower_spot
from shared.gust_log import read
from shared.settings import SettingWrong, load

MAIN_FOLDER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def setup_for(flight, **changes):
    return setups.options(load())['first'] | {'flight': flight} | {
        '%s.%s' % (flight, name): value for name, value in changes.items()}


class Page:
    """Plays the page and the person, in pretend time, so a whole flight takes a moment."""

    def __init__(self, go='go', quick=False):
        self.folder = tempfile.TemporaryDirectory()
        unittest.addModuleCleanup(self.folder.cleanup)
        self.go, self.later, self.typed = go, [], []
        self.alive = True
        self.stages, self.frames = [], []
        self.pilot = Pilot(self.hear, self.keyboard, self.folder.name, self.new_world,
                           lambda: self.world.now_us() / 1e6, quick=quick)
        self.world = PretendTime()

    def new_world(self):
        self.world = PretendTime()
        self.pilot.drawn_at = -1e9
        return self.world

    def keyboard(self):
        typed, self.typed = self.typed, []
        return typed

    def at(self, seconds, action):
        """Do this so long after takeoff."""
        self.later.append((seconds, action))

    def press(self):
        self.pilot.hear('press', {'from': 'button', 'at': time.time() * 1000})

    def hear(self, kind, data):
        if kind == 'info':
            if not self.stages or self.stages[-1] != data['stage']:
                self.stages.append(data['stage'])
                if data['stage'] == 'asking' and self.go is not None:
                    self.answer()
            return
        self.frames.append(data)
        json.dumps(data, allow_nan=False)
        if self.alive:
            self.pilot.hear('drawn', data['n'])
        for item in [i for i in self.later if data['stage'] in ('flying', 'landing')
                     and data['t'] >= i[0]]:
            self.later.remove(item)
            item[1]()

    def answer(self):
        self.pilot.hear('line', {'text': self.go})

    def fly(self, flight='hover', problem='', setup=None):
        with contextlib.redirect_stdout(io.StringIO()) as self.printed:
            self.pilot.one_flight(setup or setup_for(flight), problem)
        return self.pilot.info

    @property
    def drone(self):
        return self.pilot.drone

    @property
    def flight(self):
        return self.pilot.flight


class FlyingTests(unittest.TestCase):
    def test_every_flight_runs_to_the_end(self):
        for flight in setups.MARK_FLIGHTS | setups.PATHS:
            with self.subTest(flight=flight):
                page = Page()
                info = page.fly(setup=setup_for(flight, **({'laps': 1} if flight in setups.PATHS
                                                           else {})))
                self.assertEqual(info['stage'], 'over')
                self.assertEqual(info['result']['title'], 'Flew it all')
                self.assertEqual(page.stages, ['listening', 'asking', 'flying', 'landing', 'over'])
                self.assertTrue(page.drone.landed_softly and page.drone.locked)

    def test_the_numbers_on_the_sliders_are_flown(self):
        page = Page()
        page.fly(setup=setup_for('circle', size=0.8, height=0.9, speed=0.2, laps=2))
        spots = [f['p'] for f in page.frames if f['stage'] == 'flying']
        across = max(p[1] for p in spots) - min(p[1] for p in spots)
        self.assertAlmostEqual(across, 0.8, delta=0.08)
        self.assertAlmostEqual(max(p[2] for p in spots), 0.9, delta=0.05)

    def test_logs_are_named_sim(self):
        for flight in ('hover', 'line'):
            page = Page()
            page.fly(setup=setup_for(flight))
            self.assertIn('_SIM-', os.listdir(page.folder.name)[0])

    def test_it_picks_the_drone(self):
        page = Page()
        page.fly(setup=setup_for('trip') | {'drone': 'Drone 2'})
        self.assertEqual(page.flight.settings.get('run.follower_drone'), 'Drone 2')
        self.assertEqual(page.drone.name, 'Pretend Drone 2')


class GoTests(unittest.TestCase):
    def test_only_go_flies(self):
        for word in ('', 'yes', 'go go', 'goo', 'go\nx', 'no'):
            with self.subTest(word=word):
                page = Page(go=word)
                info = page.fly()
                self.assertEqual(info['stage'], 'blocked')
                self.assertIsNone(page.flight.took_off_us)
                self.assertEqual(page.drone.modes, [])

    def test_go_typed_before_the_question_is_not_an_answer(self):
        page = Page(go=None)
        page.pilot.inbox.append(('line', {'text': 'go'}))
        seen = []
        ask = page.pilot.asked

        def asked():
            ask()
            seen.append(list(page.pilot.inbox))
            page.pilot.hear('line', {'text': ''})
        page.pilot.asked = asked
        self.assertEqual(page.fly()['stage'], 'blocked')
        self.assertEqual(seen, [[]])

    def test_a_press_together_with_go_does_not_fly(self):
        page = Page()
        ask = page.pilot.asked
        page.pilot.asked = lambda: (ask(), page.press())
        self.assertEqual(page.fly()['stage'], 'blocked')
        self.assertIsNone(page.flight.took_off_us)

    def test_the_enter_after_go_is_not_a_press(self):
        page = Page()
        page.at(1, lambda: self.assertEqual(page.flight._presses, 0))
        self.assertIsNone(page.fly()['why'] or None)
        self.assertEqual(page.later, [])
        self.assertIsNone(page.flight.stopped_early)

    def test_cancel_before_takeoff(self):
        for stage in ('listening', 'asking'):
            page = Page(go=None)
            hear = page.pilot.tell

            def tell(kind, data, stage=stage, hear=hear, page=page):
                hear(kind, data)
                if data['stage'] == stage:
                    page.pilot.hear('cancel', {})
            page.pilot.tell = tell
            self.assertEqual(page.fly()['stage'], 'ready')
            self.assertIsNone(page.flight.took_off_us)

    def test_no_second_flight_by_itself(self):
        page = Page()
        page.fly()
        page.pilot.terminal_gone = True              # so work() returns right away
        took_off = page.flight.took_off_us
        page.pilot.hear('line', {'text': 'go'})
        page.pilot.hear('press', {})
        page.pilot.terminal_gone = False
        page.keyboard_calls = 0

        def keyboard():
            page.keyboard_calls += 1
            return [None] if page.keyboard_calls > 5 else []
        page.pilot.keyboard = keyboard
        page.pilot.work()
        self.assertEqual(page.flight.took_off_us, took_off)
        self.assertEqual(page.pilot.info['stage'], 'over')


class StoppingTests(unittest.TestCase):
    def test_one_press_lands(self):
        page = Page()
        page.at(4, page.press)
        info = page.fly()
        self.assertIn('ENTER', page.flight.stopped_early)
        self.assertEqual(info['result']['title'], 'Landed early')
        self.assertTrue(page.drone.landed_softly)
        self.assertIsNone(page.drone.dropped_from)

    def test_button_key_and_terminal_count_together(self):
        """Any two of them cut the motors, however long after."""
        ways = {'page': lambda page: page.press(),
                'terminal': lambda page: page.typed.append('\n'),
                'ctrl_c': lambda page: page.flight.pressed_ctrl_c()}
        for first in ways:
            for second in ways:
                with self.subTest(first=first, second=second):
                    page = Page()
                    page.at(4, lambda: ways[first](page))
                    page.at(5, lambda: ways[second](page))
                    info = page.fly()
                    self.assertIn('MOTORS CUT', page.flight.stopped_early)
                    self.assertEqual(info['result']['title'], 'Motors cut. It dropped')
                    self.assertEqual(info['presses'], 2)

    def test_enter_on_an_empty_go_box_still_counts_in_the_air(self):
        """The page may not know yet that it's flying. In Terminal this is a press too."""
        page = Page()
        page.at(0.0, lambda: page.pilot.hear('line', {'text': ''}))
        page.fly()
        self.assertIn('ENTER', page.flight.stopped_early)

    def test_a_press_is_acted_on_in_the_next_step(self):
        page = Page()
        when = []
        page.at(4, lambda: (when.append(page.flight.seconds()), page.press()))
        page.fly()
        landing = next(f['t'] for f in page.frames if f['stage'] == 'landing')
        self.assertLessEqual(landing - when[0], 0.025)

    def test_a_closed_hidden_or_frozen_page_lands(self):
        page = Page()
        gone = []
        page.at(3, lambda: (setattr(page, 'alive', False), gone.append(page.flight.seconds())))
        page.fly()
        self.assertEqual(page.flight.stopped_early, PAGE_GONE)
        self.assertTrue(page.drone.landed_softly)
        landing = next(f['t'] for f in page.frames if f['stage'] == 'landing')
        limit = load().get('drone_app.page_gone_s')
        self.assertAlmostEqual(landing - gone[0], limit, delta=0.06)

    def test_a_short_hiccup_does_not_land(self):
        page = Page()
        page.at(3, lambda: setattr(page, 'alive', False))
        page.at(3.8, lambda: setattr(page, 'alive', True))
        page.fly()
        self.assertIsNone(page.flight.stopped_early)

    def test_old_pictures_do_not_count(self):
        """A page that wakes up and draws an old picture isn't showing what's happening."""
        page = Page()
        page.at(3, lambda: setattr(page, 'alive', False))
        for n in range(20):
            page.at(3 + n / 10, lambda: page.pilot.hear('drawn', page.frames[5]['n']))
        page.fly()
        self.assertEqual(page.flight.stopped_early, PAGE_GONE)

    def test_a_closed_terminal_lands(self):
        page = Page()
        page.at(3, lambda: page.typed.append(None))
        page.fly()
        self.assertIn('keyboard was disconnected', page.flight.stopped_early)
        self.assertTrue(page.drone.landed_softly)

    def test_the_second_press_works_after_the_page_was_gone(self):
        page = Page()
        page.at(3, lambda: setattr(page, 'alive', False))
        page.at(4.3, page.press)
        page.at(4.5, page.press)
        page.fly()
        self.assertIn('MOTORS CUT', page.flight.stopped_early)


class CheckTests(unittest.TestCase):
    def blocked(self, page, name, problem=''):
        info = page.fly(problem=problem)
        self.assertEqual(info['stage'], 'blocked')
        self.assertIsNone(page.flight.took_off_us)
        self.assertEqual(page.drone.modes, [])
        bad = [row for row in info['checks'] if not row['ok']]
        self.assertIn(name, [row['name'] for row in bad])
        for row in bad:
            self.assertTrue(row['fix'], row)
        return bad

    def test_each_failed_check_blocks_takeoff(self):
        """The problems are the ones flight.py finds. Each one has to get its own advice."""
        for problem, name in (('battery', 'Battery is full enough'),
                              ('place', 'On its start spot'),
                              ('turned', 'Pointing the right way'),
                              ('station', 'Both base stations are heard'),
                              ('app', 'Our landing app answers')):
            with self.subTest(problem=problem):
                self.blocked(Page(), name, problem)

    def test_more_things_that_break(self):
        for name, breaks in (('Radio link', {'link_open': False}),
                             ('Readings arrive', {'silent': True}),
                             ('Not tipped over or locked', {'locked': True}),
                             ('Not tipped over or locked', {'flipped': True}),
                             ('Lighthouse deck is on', {'deck': False}),
                             ('The usual flying settings', {'kp': 1.0}),
                             ('Position tracking is steady', {'blind': True})):
            with self.subTest(breaks=breaks):
                page = Page()
                kind = page.pilot.kind

                def broken(flight_class, kind=kind, page=page, breaks=breaks):
                    for what, value in breaks.items():
                        setattr(page.drone, what, value)
                    return kind(flight_class)
                page.pilot.kind = broken
                self.blocked(page, name)

    def test_a_page_nobody_sees_blocks_takeoff(self):
        page = Page()
        page.alive = False
        self.blocked(page, 'This page is in view')

    def test_it_checks_again_right_after_go(self):
        page = Page()
        ask = page.pilot.asked

        def asked():
            ask()
            page.drone.battery_v = 3.9
        page.pilot.asked = asked
        page.go = None
        frames = []
        hear = page.hear

        def tell(kind, data):
            hear(kind, data)
            if kind == 'frame' and data['stage'] == 'asking':
                frames.append(1)
                if len(frames) == 50:
                    page.pilot.hear('line', {'text': 'go'})
        page.pilot.tell = tell
        self.blocked(page, 'Battery is full enough')

    def test_every_check_in_flight_has_advice(self):
        """If someone changes the words in flight/, this says that the advice went missing."""
        with open(os.path.join(MAIN_FOLDER, 'flight', 'flight.py')) as f:
            body = f.read().split('def problems_before_takeoff')[1].split('def take_off')[0]
        found = re.findall(r"add\((?:'|\")((?:[^'\"\\]|'(?=[a-z]))+)", body)
        self.assertGreater(len(found), 15)
        for words in found:
            words = re.sub(r'%[.\d]*[df]', '1', words)
            known = [name for name, pattern, _ in checks.CHECKS if re.search(pattern, words)]
            self.assertEqual(len(known), 1, words)

    def test_no_ticks_for_checks_that_did_not_run(self):
        rows = checks.explain(['Drone 1: lost its radio link'])
        self.assertEqual([row['ok'] for row in rows], [False])

    def test_unknown_words_are_still_shown(self):
        self.assertIn('Something new', [row['problem'] for row in checks.explain(['something new'])
                                        if not row['ok']])


class ProblemInTheAirTests(unittest.TestCase):
    def test_a_push_lands_it(self):
        page = Page()
        page.fly(setup=setup_for('circle'), problem='push')
        self.assertIn('from its spot', page.flight.stopped_early)

    def test_a_lost_radio_lands_by_itself(self):
        page = Page()
        page.fly(problem='radio', setup=setup_for('hover', up=15))
        self.assertIn('stopped sending readings', page.flight.stopped_early)
        self.assertTrue(page.drone.landed_softly)

    def test_a_number_the_drone_does_not_know(self):
        page = Page()
        page.at(3, lambda: setattr(page.drone, 'broken', ('x_m', 'y_m')))
        page.fly()                    # hear() checks that every frame is real JSON, with no NaN
        self.assertIn('sideways position', page.flight.stopped_early)


class SetupTests(unittest.TestCase):
    def test_hover_and_trip_keep_their_height_and_speed(self):
        for flight in setups.MARK_FLIGHTS:
            ready = setups.build(setup_for(flight, height=1.5, speed=0.5, size=1.0))
            self.assertEqual(ready.plan.above[2], 0.4)
            self.assertEqual(ready.plan.across.speed, 0.2)

    def test_bad_setups_are_refused(self):
        bad = [{}, {'drone': 'Both', 'flight': 'hover'}, {'drone': 'Drone 1', 'flight': 'loop'},
               setup_for('circle', size=5.0), setup_for('circle', size=float('nan')),
               setup_for('circle', speed='0.3'), setup_for('circle', laps=True),
               setup_for('circle', height=None)]
        for setup in bad:
            with self.subTest(setup=setup):
                with self.assertRaises(SettingWrong):
                    setups.build(setup)
                self.assertFalse(setups.preview(setup)['ok'])

    def test_a_setup_that_does_not_fit_never_gets_to_the_checks(self):
        page = Page()
        info = page.fly(setup=setup_for('helix', height=0.5))
        self.assertEqual(info['stage'], 'blocked')
        self.assertIn("doesn't fit", info['why'])
        self.assertIsNone(page.flight)

    def test_the_ends_of_each_slider_fit_and_one_step_more_does_not(self):
        for flight in setups.PATHS:
            setup = setup_for(flight)
            answer = setups.preview(setup)
            self.assertTrue(answer['ok'])
            for slider, ends in answer['ranges'].items():
                step, limits = setups.SLIDERS[slider][2], setups.limits(load(), slider)
                for end, way in zip(ends, (-1, 1)):
                    with self.subTest(flight=flight, slider=slider, end=end):
                        name = '%s.%s' % (flight, slider)
                        self.assertEqual(setups.problems(setups.build(setup | {name: end})), [])
                        more = end + way * step
                        if limits[0] - 1e-9 <= more <= limits[1] + 1e-9:
                            self.assertTrue(setups.problems(setups.build(setup | {name: more})))

    def test_the_room_in_the_picture_comes_from_the_settings(self):
        room = setups.room_to_draw(load())
        self.assertAlmostEqual(room['side_y'] - room['desk_y'], 4.11, delta=0.01)      # the tape: 4.115 m
        self.assertEqual(room['marks'], [[0.0, 0.0], [1.0, 0.0]])
        self.assertAlmostEqual(room['stations'][0]['at'][0], 2.358)        # as the Crazyflie app said
        self.assertAlmostEqual(room['stations'][1]['at'][0], 2.788)
        wider = setups.room_to_draw(load().changed({'sim.furniture.desk.height_m': 0.9}))
        self.assertEqual(wider['furniture']['desk'][2], 0.9)
        json.dumps(room, allow_nan=False)

    def test_the_3d_room_is_not_in_this_repo(self):
        """It lies in a folder next to this one."""
        for name in (os.path.join(WEB, 'room'), os.path.join(os.path.dirname(WEB), 'room_build')):
            self.assertFalse(os.path.exists(name), name)

    def test_the_room_comes_from_outside(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {'SENTINEL_ROOM': folder}):
            self.assertIsNone(server.room_folder())            # not all there yet
            for name, _ in server.ROOM_FILES.values():
                with open(os.path.join(folder, name), 'w') as f:
                    f.write('x')
            self.assertEqual(server.room_folder(), folder)

    def test_a_room_on_this_computer_is_not_older_than_the_settings(self):
        """After a new measurement, build the room again."""
        folder = server.room_folder()
        if not folder:
            self.skipTest('the 3D room is not on this computer')
        with open(os.path.join(folder, 'room.js')) as f:
            built = json.loads(f.read().split('export default ')[1].rstrip().rstrip(';'))
        self.assertEqual(built['built_from'], json.loads(json.dumps(setups.room_to_draw(load()))))

    def test_every_file_the_page_loads_is_served(self):
        for name, _ in FILES.values():
            self.assertTrue(os.path.exists(os.path.join(WEB, name)), name)
        wanted = []
        for name in ('page.html', 'page.css', 'stage.js', 'effects.js', 'room3d.js',
                     'lib/UnrealBloomPass.js', 'lib/Pass.js', 'lib/Reflector.js'):
            with open(os.path.join(WEB, name)) as f:
                found = re.findall(r'''(?:src="|href="|url\(|from '\./)([\w./]+)''', f.read())
            wanted += [os.path.join(os.path.dirname(name), other) for other in found]
        self.assertGreater(len(wanted), 8)
        for name in wanted:
            self.assertIn('/' + name, FILES | server.ROOM_FILES)

    def test_the_hands_off_switches(self):
        settings = load()
        for name in ('drone_app.real_flights_allowed', 'flight.phase_0_page_approved',
                     'fans.full_wall_allowed', 'phase0_flight.real_scout_recording_allowed'):
            self.assertIs(settings.get(name), False, name)
        self.assertTrue(settings.is_unknown('analysis.approved_by'))
        for flight in setups.MARK_FLIGHTS | setups.PATHS:
            used = setups.build(setup_for(flight)).settings
            self.assertIs(used.get('flight.phase_0_page_approved'), False)
            self.assertIs(used.get('fans.full_wall_allowed'), False)
            self.assertEqual(used.get('run.fan_percent'), 0)

    def test_the_radio_never_opens(self):
        """Even with the switch on. Any try to load the radio code would stop this program."""
        code = '''
import sys
for name in ("cflib", "flight.radio_drone", "serial"):
    sys.modules[name] = None
from shared import settings
before = settings.load
settings.load = lambda *a: before(*a).changed({"drone_app.real_flights_allowed": True})
import drone_app.__main__, drone_app.server
from tests.test_drone_control_app import Page
assert Page().fly()["result"]["title"] == "Flew it all"
'''
        done = subprocess.run([sys.executable, '-c', code], cwd=MAIN_FOLDER, timeout=60,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


class SteeringTests(unittest.TestCase):
    """Moving the target in the air."""
    EVERY = tuple(setups.MARK_FLIGHTS | setups.FREE | setups.PATHS)

    def plan(self, flight='circle', **changes):
        plan = SteeredPlan(setups.build(setup_for(flight, **changes)))
        plan.wishes = 0
        return plan

    def run_plan(self, plan, wishes, until=None):
        """wishes: {time: what the page sends}. Returns the target at every 20 ms."""
        spots, wishes, seconds = [], sorted(wishes.items()), 0.0
        while seconds < (until or plan.end_s):
            while wishes and wishes[0][0] <= seconds:
                plan.wishes += 1
                plan.steer(wishes.pop(0)[1] | {'number': plan.wishes}, seconds)
            plan.advance(seconds)
            spots.append(plan.spot(seconds))
            seconds += 0.02
        return spots

    def hold(self, push, start, end):
        """A key held down. The page says so every 0.15 s, and once when it's let go."""
        said = {start + n * 0.15: {'push': push} for n in range(int((end - start) / 0.15) + 1)}
        return said | {end: {'push': [0, 0, 0]}}

    def hardest(self, spots):
        """The strongest speeding up or slowing down of the target, in m/s2."""
        speeds = [[(q - p) / 0.02 for p, q in zip(a, b)] for a, b in zip(spots, spots[1:])]
        return max(math.dist(a, b) / 0.02 for a, b in zip(speeds, speeds[1:]))

    def test_untouched_it_is_exactly_the_old_plan(self):
        for flight in self.EVERY:
            plan = self.plan(flight)
            base = plan.base
            self.assertAlmostEqual(plan.end_s, base.end_s)
            self.assertAlmostEqual(plan.path_start_s, base.path_start_s)
            for n, spot in enumerate(self.run_plan(plan, {})):
                self.assertLess(math.dist(spot, base.spot(n * 0.02)), 1e-9, flight)
            self.assertFalse(plan.steered)
            self.assertEqual(plan.above, base.above)

    def test_a_key_moves_it_gently_and_letting_go_stops_it(self):
        plan = self.plan('hover', up=15)
        spots = self.run_plan(plan, self.hold([1, 0, 0], 4, 6), until=12)
        x = [spot[0] for spot in spots]
        let_go = x[int(6 / 0.02)]
        self.assertGreater(let_go - x[0], 0.3)
        self.assertAlmostEqual(x[-1], let_go + 0.2 ** 2 / 2 / 0.5, delta=0.01)
        self.assertEqual(x[int(6.6 / 0.02)], x[-1])
        self.assertLessEqual(self.hardest(spots[150:]), 0.5 * 1.02)

    def test_a_diagonal_is_not_faster(self):
        plan = self.plan('hover', up=15)
        spots = self.run_plan(plan, self.hold([1, 1, 0], 4, 6), until=8)
        fastest = max(math.dist(a, b) / 0.02 for a, b in zip(spots[150:], spots[151:]))
        self.assertLessEqual(fastest, 0.2 * 1.01)

    def test_a_drag_gets_there_without_going_past(self):
        plan = self.plan('hover', up=20)
        spots = self.run_plan(plan, {4: {'drag': [0.3, -0.2]}}, until=12)
        self.assertAlmostEqual(plan.shift[0], 0.3, places=2)
        self.assertAlmostEqual(plan.shift[1], -0.2, places=2)
        x1 = plan.floor_spot
        self.assertLessEqual(max(s[0] - x1[0] for s in spots), 0.301)
        self.assertLessEqual(self.hardest(spots[150:]), 0.5 * 1.1)

    def test_a_key_nobody_hears_about_any_more_stops(self):
        plan = self.plan('hover', up=15)
        self.run_plan(plan, {4: {'push': [1, 0, 0]}}, until=12)
        self.assertLess(plan.shift[0], 0.2 * 0.5 + 0.05)
        self.assertEqual(plan.drift, [0.0, 0.0, 0.0])

    def test_an_overtaken_or_strange_wish_changes_nothing(self):
        plan = self.plan('circle')
        plan.advance(5)
        plan.steer({'number': 5, 'push': [0, 0, 0]}, 5)
        for wish in ({'number': 4, 'push': [1, 0, 0]}, {'push': [1, 0, 0]},
                     {'number': 6, 'push': [1, 0]}, {'number': 6, 'push': 'up'},
                     {'number': 6, 'push': [float('nan')] * 3}, {'number': 6, 'drag': 3},
                     {'number': 6, 'speed': '9'}, {'number': 6, 'height': None},
                     {'number': float('inf'), 'push': [1, 0, 0]}, {'number': True}):
            plan.steer(wish, 5)
        plan.advance(7)
        self.assertFalse(plan.steered)
        plan.steer({'number': 7, 'push': [1e9, -1e9, 1e9]}, 7)
        self.assertLessEqual(max(map(abs, plan.push)), 1.0)
        plan.steer({'number': 8, 'speed': 50}, 7)
        self.assertAlmostEqual(plan.pace_wanted * plan.usual, 0.5)

    def test_wild_steering_stays_gentle_and_inside_the_room(self):
        """Random keys, drags and sliders. Nothing may be rougher than the settings allow."""
        for flight in self.EVERY:
            chance = random.Random(flight)
            plan = self.plan(flight)
            wishes = {n * 0.11: chance.choice([
                {'push': [chance.uniform(-1, 1) for _ in range(3)]},
                {'drag': [chance.uniform(-2, 2), chance.uniform(-2, 2)]}, {'drag': None},
                {'height': chance.uniform(0, 3)}, {'speed': chance.uniform(0, 1)}])
                for n in range(700)}
            spots = self.run_plan(plan, wishes)
            shifts = [shift for _, shift in plan.past]
            for axis, (low, high) in enumerate(plan.box):
                self.assertGreaterEqual(min(s[axis] for s in shifts), low)
                self.assertLessEqual(max(s[axis] for s in shifts), high)
            speeds = [[(b - a) / 0.01 for a, b in zip(p, q)] for p, q in zip(shifts, shifts[1:])]
            for a, b in zip(speeds, speeds[1:]):
                self.assertLessEqual(math.dist(a[:2], b[:2]) / 0.01, 0.5 * 1.35, flight)
                self.assertLessEqual(abs(b[2] - a[2]) / 0.01, 0.5 * 1.35, flight)
            self.assertLess(max(math.dist(a, b) for a, b in zip(spots, spots[1:])), 0.02)
            self.assertLess(math.dist(spots[-1], plan.above), 0.01)

    def test_a_faster_line_still_turns_gently(self):
        for speed in (0.5, 0.1):
            plan = self.plan('line', laps=3, size=1.0)
            usual = plan.end_s
            spots = self.run_plan(plan, {5: {'speed': speed}})
            # A little over, because it's worked out in steps of 10 ms and looked at every 20
            self.assertLessEqual(self.hardest(spots), 0.5 * 1.3)
            fastest = max(math.dist(a, b) / 0.02 for a, b in zip(spots, spots[1:]))
            if speed > 0.3:
                self.assertGreater(fastest, 0.35)
                self.assertLess(len(spots) * 0.02, usual)
            else:
                self.assertGreater(len(spots) * 0.02, usual)

    def test_every_corner_it_can_be_moved_to_fits(self):
        for flight in setups.PATHS:
            plan = self.plan(flight, size=0.6)
            for x in plan.box[0]:
                for y in plan.box[1]:
                    for z in plan.box[2]:
                        ready = setups.build(setup_for(flight, size=0.6))
                        spot = follower_spot(ready.settings)
                        moved = make_plans(ready.settings, {'follower': (
                            spot[0] + x, spot[1] + y, spot[2] + z)}, ready.plan.laps)
                        self.assertEqual(room_problems(ready.settings, moved), [])

    def test_it_never_changes_its_mind_about_the_past(self):
        plan = self.plan('circle')
        plan.advance(5)
        plan.steer({'number': 1, 'push': [1, 0, 0]}, 5)
        plan.advance(5.5)
        before = [plan.spot(5 + n / 100) for n in range(50)]
        plan.steer({'number': 2, 'drag': [-0.5, 0.5], 'speed': 0.5}, 5.5)
        plan.advance(7)
        for a, b in zip(before, [plan.spot(5 + n / 100) for n in range(50)]):
            self.assertLess(math.dist(a, b), 1e-9)

    def steered_flight(self, page, wish, seconds=(4, 7), **more):
        number = iter(range(1, 10_000))
        for n in range(int((seconds[1] - seconds[0]) / 0.1)):
            page.at(seconds[0] + n / 10, lambda: page.pilot.hear(
                'steer', wish | {'number': next(number)}))
        return page.fly(**more)

    def test_the_safety_checks_follow_the_moved_target(self):
        """It's moved much farther than the 0.30 m where a drone has to land."""
        for flight in ('hover', 'circle', 'line', 'helix'):
            page = Page()
            changes = {'up': 15} if flight == 'hover' else {'laps': 3 if flight == 'circle' else 1}
            info = self.steered_flight(page, {'push': [0, 1, 0]}, (5, 8),
                                       setup=setup_for(flight, **changes))
            self.assertIsNone(page.flight.stopped_early, flight)
            self.assertGreater(page.pilot.plan.shift[1], 0.4)
            self.assertLess(page.flight.drones['follower'].farthest_m, 0.15)
            self.assertAlmostEqual(page.drone.position[1], page.pilot.plan.above[1], delta=0.05)
            self.assertTrue(page.drone.landed_softly)
            self.assertEqual(info['result']['title'], 'Flew it all')

    def test_it_still_lands_a_drone_that_leaves_the_moved_target(self):
        page = Page()
        self.steered_flight(page, {'push': [0, -1, 0]}, (3, 6), problem='push',
                            setup=setup_for('hover', up=15))
        self.assertIn('from its spot', page.flight.stopped_early)

    def test_a_press_while_a_key_is_held_lands_right_there(self):
        page = Page()
        page.at(6, page.press)
        self.steered_flight(page, {'push': [1, 0, 0]}, (4, 8), setup=setup_for('hover', up=15))
        landing = next(f['p'] for f in page.frames if f['stage'] == 'landing')
        self.assertLess(math.dist(landing[:2], page.drone.position[:2]), 0.10)
        self.assertTrue(page.drone.landed_softly)

    def test_a_page_that_dies_with_a_key_held(self):
        page = Page()
        page.at(5, lambda: setattr(page, 'alive', False))
        page.at(4.9, lambda: page.pilot.hear('steer', {'number': 1, 'push': [1, 0, 0]}))
        page.fly(setup=setup_for('hover', up=15))
        self.assertEqual(page.flight.stopped_early, PAGE_GONE)
        self.assertLess(page.pilot.plan.shift[0], 0.2)

    def test_hover_and_trip_cannot_change_height_or_speed(self):
        page = Page()
        self.steered_flight(page, {'push': [0, 0, 1], 'height': 1.0, 'speed': 0.5},
                            setup=setup_for('hover', up=10))
        self.assertLess(page.drone.highest, 0.45)
        self.assertFalse(page.pilot.plan.steered)
        self.assertEqual(page.pilot.info['live'], [])

    def test_the_log_says_when_a_person_moved_it(self):
        for wish, expected in (({'push': [1, 0, 0]}, 1), ({'push': [0, 0, 0]}, 0)):
            page = Page()
            self.steered_flight(page, wish, setup=setup_for('hover', up=10))
            run = os.path.join(page.folder.name, os.listdir(page.folder.name)[0])
            events = [row['event'] for row in read(run, 'events')]
            self.assertEqual(events.count('steered'), expected)


class RealSpeedTests(unittest.TestCase):
    def test_it_keeps_up_with_the_clock_even_after_a_pause(self):
        world = RealSpeed()
        for _ in range(10):
            world.sleep(0.02)
        self.assertAlmostEqual(world.now_us(), world.wall_us(), delta=5000)
        time.sleep(0.3)
        world.sleep(0.02)
        self.assertAlmostEqual(world.now_us(), world.wall_us(), delta=5000)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.news, self.passed = News(), []
        self.server = make_server('secret', 0, self.news, lambda *what: self.passed.append(what))
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.news.end)

    def ask(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection(HERE, self.port, timeout=5)
        self.addCleanup(connection.close)
        headers = {'X-Sentinel': 'secret'} | {k.replace('_', '-'): v for k, v in headers.items()}
        connection.request(method, path, body, {k: v for k, v in headers.items() if v is not None})
        return connection.getresponse()

    def test_only_this_computer(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')

    def test_our_own_page_works(self):
        self.assertEqual(self.ask('GET', '/', X_Sentinel=None).status, 200)
        self.assertEqual(self.ask('POST', '/do/press', '{"at": 1}').status, 200)
        self.assertEqual(self.passed, [('press', {'at': 1})])

    def test_other_pages_are_refused(self):
        for headers in ({'X_Sentinel': None}, {'X_Sentinel': 'wrong'}, {'X_Sentinel': 'sécret'},
                        {'Origin': 'https://example.com'}, {'Origin': 'null'},
                        {'Host': 'example.com:%d' % self.port}):
            with self.subTest(headers=headers):
                for method, path in (('POST', '/do/press'), ('POST', '/do/line'),
                                     ('GET', '/news')):
                    self.assertEqual(self.ask(method, path, '{}', **headers).status, 403)
        self.assertEqual(self.passed, [])

    def test_strange_requests(self):
        for path, body in (('/do/press', '[1]'), ('/do/press', 'x'), ('/do/drawn', '"1"'),
                           ('/do/preview', '{"setup": 3}'), ('/do/fans', '{}'),
                           ('/do/press', ' ' * 30_000)):
            self.assertIn(self.ask('POST', path, body).status, (400, 404, 409))
        self.assertEqual(self.ask('GET', '/../settings.toml').status, 404)
        self.assertEqual(self.passed, [])

    def test_no_preview_work_during_a_flight(self):
        body = json.dumps({'setup': setup_for('hover')})
        self.assertEqual(self.ask('POST', '/do/preview', body).status, 200)
        self.news.add('info', {'stage': 'flying'})
        self.assertEqual(self.ask('POST', '/do/preview', body).status, 409)

    def test_a_page_that_comes_before_the_first_news_waits_for_it(self):
        answer = self.ask('GET', '/news')
        time.sleep(0.1)                             # it is waiting now, with nothing to send
        self.news.add('info', {'stage': 'ready'})
        self.assertEqual(json.loads(answer.readline()), ['info', {'stage': 'ready'}])

    def test_a_page_that_reads_slowly_holds_nobody_up(self):
        self.news.add('info', {'stage': 'flying'})
        self.ask('GET', '/news')                    # opens it and never reads it
        began = time.monotonic()
        for n in range(20_000):
            self.news.add('frame', {'n': n, 'p': [0.1] * 20})
        self.assertLess(time.monotonic() - began, 5)
        self.assertLessEqual(len(self.news.frames), 10)


@unittest.skipIf(os.name == 'nt', 'Ctrl+C works differently there')
class WholeAppTests(unittest.TestCase):
    """The real program, in real time, with this test as the page."""

    def test_start_fly_and_stop_with_ctrl_c(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        app = subprocess.Popen(
            [sys.executable, '-u', '-m', 'drone_app', '--no-browser', '--port', '0', '--out',
             folder.name], cwd=MAIN_FOLDER, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.addCleanup(app.stdout.close)
        self.addCleanup(app.stdin.close)
        self.addCleanup(app.wait)
        self.addCleanup(lambda: app.poll() is None and os.killpg(app.pid, signal.SIGKILL))
        address = next(m for m in (re.search(r'127.0.0.1:(\d+)/#(\S+)', line)
                                   for line in app.stdout) if m)
        port, word = int(address[1]), address[2]

        def do(what, data):
            line = http.client.HTTPConnection(HERE, port, timeout=5)
            line.request('POST', '/do/' + what, json.dumps(data), {'X-Sentinel': word})
            self.assertEqual(line.getresponse().status, 200)
            line.close()
        news = http.client.HTTPConnection(HERE, port, timeout=10)
        self.addCleanup(news.close)
        news.request('GET', '/news', headers={'X-Sentinel': word})
        stage, info, pressed, drawn, rates = None, None, False, 0, []
        for line in news.getresponse():
            if not line.strip():
                continue
            kind, data = json.loads(line)
            if kind == 'frame':
                if data['n'] >= drawn + 5:
                    drawn = data['n']
                    do('drawn', drawn)
                if data['stage'] == 'flying' and data['t'] > 2 and not pressed:
                    pressed = True
                    rates.append(data['rate'])
                    os.killpg(app.pid, signal.SIGINT)     # Ctrl+C reaches both processes
                continue
            info = data
            if data['stage'] != stage:
                stage = data['stage']
                if stage == 'ready':
                    do('check', {'setup': setup_for('hover')})
                elif stage == 'asking':
                    do('line', {'text': 'go'})
                elif stage in ('over', 'blocked'):
                    break
        self.assertEqual(stage, 'over', info)
        self.assertEqual(info['result']['title'], 'Landed early')
        self.assertIn('Ctrl+C', info['result']['lines'][0])
        self.assertAlmostEqual(rates[0], 50, delta=5)
        os.killpg(app.pid, signal.SIGINT)                 # on the ground it closes the app
        self.assertEqual(app.wait(timeout=10), 0)


if __name__ == '__main__':
    unittest.main()
