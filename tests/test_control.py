"""Tests the controllers, the warning response and the freeze step. Nothing here can move hardware."""

import contextlib
import glob
import io
import json
import math
import os
import random
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO)

from control import freeze as freezing  # noqa: E402
from control.follower import FollowerController, ResetGate, still_needed  # noqa: E402
from control.freeze import (NotFrozen, check_ready_to_fly, freeze,  # noqa: E402
                            what_to_freeze)
from control.learning import LearningPart, world_lean  # noqa: E402
from control.pid import (DRONE_NAMES, PidCopy, check_drone_pid, command_to_send,  # noqa: E402
                         push_from_lean)
from control import pretend_gust  # noqa: E402
from control.pretend_gust import fly  # noqa: E402
from control.warning_response import WarningResponse  # noqa: E402
from estimator.small_net import SmallNet  # noqa: E402
from shared.gust_log import read  # noqa: E402
from shared.settings import SettingUnknown, SettingWrong  # noqa: E402
from shared.warning import GustWarning  # noqa: E402
from sim.run_gust import sim_settings  # noqa: E402

SPOT, STILL = (1.5, 0.0, 1.2), (0.0, 0.0, 0.0)


def pretend_fit(start=0.0):
    """A learning controller that starts from almost nothing. Good enough for tests."""
    net = SmallNet([2, 3, 4, 8], ['tanh', 'logsig', 'tanh'], seed=1)
    return {'simulated': True, 'net': net.to_dict(), 'start': [[start] * 2 for _ in range(9)]}


def warning(strength=2.0, number=1, duration=None, update=False):
    return GustWarning(number, 0, 0, strength, 2.5, 0, 0, 0.9, duration, update)


def reading(speed=(0.0, 0.0), lean=(0.0, 0.0)):
    return {'vx_m_s': speed[0], 'vy_m_s': speed[1], 'pitch_deg': lean[0], 'roll_deg': -lean[1],
            'yaw_deg': 0.0}


class PidTest(unittest.TestCase):

    def test_copy_matches_the_real_drone_code(self):
        """The last column came from Bitcraze's own C file (release 2026.08), run on a computer."""
        pid = PidCopy(sim_settings())
        for command, position, speed, lean in (
                (-0.211, -0.317, -0.083, 7.3780), (0.334, 0.24, 0.212, -0.5973),
                (-0.262, -0.315, -0.228, 8.3560), (0.24, -0.245, -0.152, 20.0),
                (0.304, -0.331, 0.085, 20.0), (-0.021, -0.329, 0.348, 6.7301),
                (0.327, 0.058, 0.306, 5.8324), (0.079, -0.055, -0.271, 13.5128),
                (-2.722, 0.758, -1.317, 5.4650), (2.984, -1.827, -0.523, 20.0),
                (-0.865, 1.482, -1.076, -0.5440), (-2.63, -1.627, 1.591, -20.0)):
            self.assertAlmostEqual(pid.lean_deg(command, position, speed), lean, places=3)

    def test_a_changed_setting_on_the_drone_is_caught(self):
        settings = sim_settings()
        drone = {name: settings.get('pid.' + ours) for ours, names in DRONE_NAMES.items()
                 for name in names} | {'stabilizer.controller': '1'}
        self.assertEqual(check_drone_pid(settings, drone.get), [])
        for name in drone:
            changed = drone | {name: 3}
            self.assertEqual(len(check_drone_pid(settings, changed.get)), 1, name)

    def test_extra_lean_comes_out_as_that_much_lean(self):
        settings = sim_settings()
        for extra in (-5, -1, 3):
            with_extra, without = PidCopy(settings), PidCopy(settings)
            command = command_to_send(settings, SPOT, STILL, (extra, 0))
            lean = (with_extra.lean_deg(command[0], 1.48, 0.1)
                    - without.lean_deg(SPOT[0], 1.48, 0.1))
            self.assertAlmostEqual(lean, extra, delta=0.01)

    def fly_a_line(self, lead):
        """How far behind the commanded spot a drone ends up at 0.3 m/s, in still air."""
        settings = sim_settings({'controller.lead_the_path': lead})
        pid, x, speed = PidCopy(settings), 0.0, 0.0
        for i in range(500):
            spot = 0.3 * i / 100
            command = command_to_send(settings, (spot, 0, 1), (0.3, 0, 0))
            speed += 0.01 * push_from_lean(pid.lean_deg(command[0], x, speed))
            x += 0.01 * speed
        return spot - x

    def test_standard_pid_flies_behind_a_moving_spot_unless_we_aim_ahead(self):
        self.assertGreater(self.fly_a_line(False), 0.12)
        self.assertLess(abs(self.fly_a_line(True)), 0.01)


class WarningResponseTest(unittest.TestCase):

    def setUp(self):
        self.settings = sim_settings()
        self.most = self.settings.get('warning_response.max_lean_deg')

    def lean(self, *warnings, until=3000):
        """The lean every 10 ms. warnings: (when it comes in, warning, arrival)."""
        response, leans = WarningResponse(self.settings), []
        for now in range(0, until, 10):
            for when, message, arrival in warnings:
                if when == now:
                    response.warn(message, arrival)
            leans.append(response.lean_deg(now))
        return leans

    def test_no_warning_is_exactly_zero(self):
        self.assertEqual(set(self.lean()), {0.0})

    def test_leans_into_the_wind_before_the_gust_and_fades_to_exactly_zero(self):
        leans = self.lean((100, warning(), 600))
        early = 600 - self.settings.get('warning_response.start_early_ms')
        self.assertEqual(set(leans[:early // 10]), {0.0})
        self.assertAlmostEqual(leans[60], -2.0 * 2.0, places=6)    # 2 degrees per m/s, 2 m/s
        self.assertEqual(set(leans[130:]), {0.0})
        self.assertTrue(all(lean <= 0 for lean in leans))

    def test_never_over_the_limit(self):
        for strength in (0.1, 3, 60):
            self.assertLessEqual(max(map(abs, self.lean((0, warning(strength), 300)))), self.most)

    def test_never_jumps(self):
        fastest = 10 * self.most / self.settings.get('warning_response.rise_ms') + 1e-9
        for arrival in (100, 500, -50):
            leans = self.lean((0, warning(60), arrival), (700, warning(60, duration=900, update=True), 0))
            self.assertLessEqual(max(abs(b - a) for a, b in zip(leans, leans[1:])), fastest)

    def test_bad_or_late_warnings_add_exactly_zero(self):
        for message, arrival in ((warning(), None), (warning(), math.nan), (warning(math.nan), 500),
                                 (warning(0.0), 500), (warning(-2.0), 500), (warning(), -5000),
                                 (warning(duration=400, update=True), 500)):
            self.assertEqual(set(self.lean((0, message, arrival))), {0.0})

    def test_duration_changes_how_long_it_leans_but_has_a_cap(self):
        def time_leaning(duration):
            return sum(lean < 0 for lean in self.lean(
                (0, warning(), 500), (510, warning(duration=duration, update=True), 500))) * 10
        self.assertLess(time_leaning(120), time_leaning(800))
        self.assertEqual(time_leaning(5000), time_leaning(60000))
        self.assertLess(time_leaning(60000), 1700)

    def test_a_late_second_message_still_counts(self):
        """It comes after the gust, so there is no arrival time. The result is the same."""
        first, second = (100, warning(), 600), warning(duration=800, update=True)
        in_time = self.lean(first, (550, second, 600))
        self.assertEqual(self.lean(first, (700, second, None)), in_time)
        self.assertLess(in_time[139], 0)                  # leans until 800 ms after it arrived
        self.assertGreater(in_time[140], in_time[139])    # and then fades

    def test_the_lean_comes_back_if_the_second_message_comes_after_the_hold(self):
        leans = self.lean((100, warning(), 600), (1300, warning(duration=800, update=True), None))
        self.assertEqual(leans[129], 0.0)                 # the 300 ms hold and the fade are over
        self.assertAlmostEqual(leans[139], -4.0, places=6)
        self.assertEqual(set(leans[170:]), {0.0})
        biggest = max(abs(b - a) for a, b in zip(leans, leans[1:]))
        self.assertLessEqual(biggest, self.most / 100 * 10 + 1e-9)       # it never jumps

    def test_a_late_second_message_never_goes_past_the_limits(self):
        leans = self.lean((100, warning(60), 600), (700, warning(60, duration=9000, update=True),
                                                    None))
        self.assertEqual(min(leans), -self.most)
        over = 600 + self.settings.get('warning_response.max_hold_ms') + self.settings.get(
            'warning_response.fade_ms')
        self.assertEqual(set(leans[over // 10 + 1:]), {0.0})

    def test_a_second_message_adds_nothing_without_a_first_one_in_time(self):
        second = warning(duration=800, update=True)
        for first in ((100, warning(), None), (100, warning(number=2), None)):
            self.assertEqual(set(self.lean(first, (150, second, None))), {0.0})
        # About another gust, or once the gust should be over, it changes nothing either
        alone = self.lean((100, warning(), 600))
        for other in ((700, warning(number=2, duration=800, update=True), None),
                      (1500, second, None), (700, warning(duration=math.nan, update=True), None)):
            self.assertEqual(self.lean((100, warning(), 600), other), alone)

    def test_only_the_first_length_counts(self):
        """A flicker after the gust must not cut the lean short."""
        messages = [(100, warning(), 600), (700, warning(duration=800, update=True), None)]
        flicker = (900, warning(duration=70, update=True), None)
        self.assertEqual(self.lean(*messages, flicker), self.lean(*messages))


class LearningTest(unittest.TestCase):

    def setUp(self):
        self.settings = sim_settings()
        self.part = LearningPart(self.settings, pretend_fit())
        self.now = 0
        self.speed = 0.0

    def blow(self, push, seconds, lean=lambda t: 0.0, cancel=True):
        """A drone that only knows its lean and the wind. Returns each lean the learning part gave."""
        given = []
        for i in range(round(seconds * 100)):
            self.now += 10
            added = self.part.lean_deg(self.now)[0]
            total = lean(i / 100) + (added if cancel else 0)
            self.speed += 0.01 * (push_from_lean(total) + push)
            self.part.read(self.now, (self.speed, 0.0), (total, 0.0))
            given.append(added)
        return given

    def test_learns_a_steady_push_and_leans_against_it(self):
        given = self.blow(0.5, 2)
        # It stops a little short on purpose, because it ignores small misses and slowly forgets.
        share = given[-1] / -math.degrees(math.atan(0.5 / 9.81))
        self.assertTrue(0.75 < share <= 1.0, share)

    def test_calm_air_leaves_the_start_exactly_as_it_was(self):
        self.blow(0.0, 10)
        self.assertEqual(self.part.moved(), 0.0)

    def test_a_lean_from_a_warning_is_not_mistaken_for_wind(self):
        """The drone moves because it leaned, not because of wind, so nothing is learned."""
        self.blow(0.0, 2, lean=lambda t: -4.0 if 0.5 < t < 1.0 else 0.0, cancel=False)
        self.assertGreater(abs(self.speed), 0.3)
        self.assertLess(self.part.moved(), 0.05)

    def test_never_over_the_limit_whatever_comes_in(self):
        dice, most = random.Random(3), self.settings.get('learning.max_lean_deg')
        for _ in range(5000):
            self.now += dice.choice((0, 5, 10, 10, 10, 20, 45))
            self.part.read(self.now, [dice.uniform(-3, 3) for _ in 'xy'],
                           [dice.uniform(-20, 20) for _ in 'xy'])
            self.assertLessEqual(math.hypot(*self.part.lean_deg(self.now)), most + 1e-9)
            if self.part.off_because and dice.random() < 0.1:
                self.part.reset(self.now)

    def check_turns_off(self, why):
        """It fades to exactly zero, and stays off until the reset."""
        self.assertEqual(self.part.off_because, why)
        leans = [self.part.lean_deg(self.now + ms)[0] for ms in range(0, 1000, 10)]
        self.assertLess(max(abs(b - a) for a, b in zip(leans, leans[1:])), 0.5)
        self.assertEqual(set(leans[40:]), {0.0})
        self.now += 1000
        self.part.read(self.now, (0.0, 0.0), (0.0, 0.0))
        self.assertEqual(self.part.lean_deg(self.now), (0.0, 0.0))
        self.part.reset(self.now)
        self.assertIsNone(self.part.off_because)

    def test_broken_reading_turns_it_off(self):
        for broken in (math.nan, math.inf):
            self.setUp()
            self.blow(0.5, 1)
            self.part.read(self.now + 10, (broken, 0.0), (0.0, 0.0))
            self.check_turns_off('broken_reading')

    def test_readings_that_stop_turn_it_off(self):
        self.blow(0.5, 1)
        self.now += 60
        self.part.lean_deg(self.now)
        self.check_turns_off('readings_stopped')
        self.setUp()
        self.blow(0.5, 1)
        self.now += 60
        self.part.read(self.now, (self.speed, 0.0), (0.0, 0.0))
        self.check_turns_off('readings_stopped')

    def test_impossible_push_turns_it_off(self):
        self.blow(8.0, 2)
        self.assertEqual(self.part.off_because, 'learned_push_too_big')

    def test_stuck_at_the_limit_turns_it_off(self):
        self.blow(1.5, 4)
        self.assertEqual(self.part.off_because, 'stuck_at_limit')

    def test_reset_goes_back_exactly_and_does_not_jump(self):
        before = self.blow(0.5, 1)[-1]
        self.assertGreater(self.part.moved(), 0.1)
        self.part.reset(self.now)
        self.assertEqual(self.part.moved(), 0.0)
        self.assertAlmostEqual(self.part.lean_deg(self.now)[0], before, delta=0.3)

    def test_one_gust_does_not_change_how_the_next_one_is_handled(self):
        def gust_after_reset():
            self.speed = 0.0
            self.part.reset(self.now)
            self.blow(0.0, 4, cancel=False)
            return self.blow(0.8, 1)
        first = gust_after_reset()
        self.blow(-1.0, 1.5)          # something very different in between
        for a, b in zip(first, gust_after_reset()):
            self.assertAlmostEqual(a, b, places=6)

    def test_lean_turns_with_the_drone(self):
        """Pitched forward but turned to face +y, the drone gets pushed toward +y."""
        for got, want in zip(world_lean(0.0, 3.0, 90.0), (0.0, 3.0)):
            self.assertAlmostEqual(got, want)
        for got, want in zip(world_lean(3.0, 0.0, 0.0), (0.0, -3.0)):
            self.assertAlmostEqual(got, want)


class FollowerTest(unittest.TestCase):

    def fly(self, test, message=None, broken=False, late_length=None):
        """The commands and the warning's own lean during 3 seconds of the same readings."""
        follower = FollowerController(sim_settings({'run.test': test}), pretend_fit())
        commands, braces, dice = [], [], random.Random(1)
        for now in range(0, 3000, 10):
            if now == 500 and message:
                follower.on_warning(message, 900)
            if now == 1400 and late_length:          # after the gust, so with no arrival time
                follower.on_warning(warning(duration=late_length, update=True), None)
            row = reading((0.2 * math.sin(now / 200) + dice.gauss(0, 0.01), 0.0))
            if broken and now > 100:
                row['vx_m_s'] = None
            follower.on_reading(row, now)
            commands.append(follower.command(SPOT, STILL, now))
            braces.append(follower.bracing.lean if follower.bracing else 0.0)
        return commands, braces

    def test_reset_forgets_the_last_warning_without_a_jump(self):
        follower = FollowerController(sim_settings({'run.test': 'T2'}))
        lean = lambda now: follower.bracing.lean_deg(now)  # noqa: E731
        follower.on_warning(warning(number=1), 300)
        leans = [lean(now) for now in range(0, 400, 10)]
        self.assertLess(leans[-1], 0)
        follower.reset(400)
        after = [lean(now) for now in range(400, 3000, 10)]
        self.assertLess(abs(after[0] - leans[-1]), 0.5)
        self.assertEqual(after[-1], 0.0)
        follower.on_warning(warning(number=1), 3300)    # the next gust may use the same number
        self.assertLess(min(lean(now) for now in range(3000, 3500, 10)), 0)

    def test_no_warning_flies_exactly_like_the_unwarned_test(self):
        for plain, warned in (('T1', 'T2'), ('T1', 'T3'), ('T4', 'T5'), ('T4', 'T6')):
            self.assertEqual(self.fly(plain)[0], self.fly(warned)[0])

    def test_pid_with_no_warning_sends_exactly_the_path(self):
        self.assertEqual(set(self.fly('T1')[0]), {SPOT})

    def test_a_test_without_warnings_ignores_one(self):
        for test in ('T1', 'T4'):
            self.assertEqual(self.fly(test)[0], self.fly(test, warning())[0])

    def test_warning_response_is_identical_for_all_warned_tests(self):
        braces = [self.fly(test, warning())[1] for test in ('T2', 'T3', 'T5', 'T6')]
        self.assertGreater(max(braces[0]), 1)
        for other in braces[1:]:
            self.assertEqual(braces[0], other)

    def test_a_late_second_message_is_treated_the_same_in_all_warned_tests(self):
        braces = [self.fly(test, warning(), late_length=800)[1] for test in ('T2', 'T3', 'T5', 'T6')]
        self.assertEqual(braces[0], braces[1])
        self.assertEqual(braces[0], braces[2])
        self.assertEqual(braces[0], braces[3])
        self.assertGreater(sum(braces[0]), 1.2 * sum(self.fly('T2', warning())[1]))
        for test in ('T1', 'T4'):
            self.assertEqual(self.fly(test)[0], self.fly(test, warning(), late_length=800)[0])

    def test_scout_and_reference_warnings_are_treated_the_same(self):
        self.assertEqual(self.fly('T5', warning())[0], self.fly('T6', warning())[0])

    def test_learning_does_change_the_flight(self):
        self.assertNotEqual(self.fly('T1')[0], self.fly('T4')[0])

    def test_with_the_learning_part_off_it_flies_exactly_like_pid(self):
        for learning, pid in (('T4', 'T1'), ('T5', 'T2')):
            self.assertEqual(self.fly(learning, warning(), broken=True)[0][60:],
                             self.fly(pid, warning(), broken=True)[0][60:])

    def test_learned_lean_only_fills_in_what_the_warning_leaves(self):
        self.assertEqual(still_needed(-5, -3), -2)
        self.assertEqual(still_needed(-2, -3), 0)
        self.assertEqual(still_needed(2, -3), 2)
        self.assertEqual(still_needed(-2, 0.0), -2)

    def test_resets_and_switch_offs_are_reported(self):
        events = []
        follower = FollowerController(sim_settings({'run.test': 'T4'}), pretend_fit(),
                                      lambda *event: events.append(event))
        follower.on_reading(reading((math.nan, 0.0)), 10)
        follower.command(SPOT, STILL, 10)
        follower.command(SPOT, STILL, 20)
        follower.reset(5000)
        self.assertEqual([(name, when) for name, when, _ in events],
                         [('learning_off', 10), ('controller_reset', 5000)])
        self.assertIn('broken_reading', events[1][2])

    def test_gust_notes_say_if_learning_switched_off_and_how_far_it_had_moved(self):
        follower = FollowerController(sim_settings({'run.test': 'T4'}), pretend_fit())
        for now in range(0, 3000, 10):          # the wind only starts pushing at 1000
            speed = 0.0 if now < 1000 else (now - 1000) / 1000
            follower.on_reading(reading((speed, 0.0)), now)
            follower.command(SPOT, STILL, now)
        early, late = follower.gust_notes(990), follower.gust_notes(2500)
        self.assertEqual(early['learned_moved_at_gust'], 0.0)
        self.assertGreater(late['learned_moved_at_gust'], 0.0)
        self.assertIsNone(late['learning_off_reason'])
        self.assertIsNone(follower.gust_notes(None)['learned_moved_at_gust'])
        follower.on_reading(reading((2.0, 0.0)), 3060)      # 70 ms after the last one
        off = follower.gust_notes(2500)
        self.assertEqual((off['learning_off_reason'], off['learning_off_shared_us']),
                         ('readings_stopped', 3_060_000))
        self.assertEqual(off['learned_moved_at_gust'], late['learned_moved_at_gust'])
        follower.reset(8000)
        self.assertEqual(set(follower.gust_notes(9000).values()), {None})

    def test_gust_notes_are_empty_with_pid(self):
        follower = FollowerController(sim_settings({'run.test': 'T2'}))
        follower.on_reading(reading((0.5, 0.0)), 10)
        self.assertEqual(set(follower.gust_notes(20).values()), {None})

    def test_learning_needs_its_fitted_file(self):
        with self.assertRaises(ValueError):
            FollowerController(sim_settings({'run.test': 'T4'}))

    def test_gate_wants_a_settled_reset_before_every_gust(self):
        gate = ResetGate(sim_settings())
        self.assertFalse(gate.may_start_gust(99_000))
        gate.was_reset(100_000)
        self.assertFalse(gate.may_start_gust(102_900))
        self.assertTrue(gate.may_start_gust(103_000))
        self.assertFalse(gate.may_start_gust(110_000))     # each gust needs its own


class FreezeTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.files = {name: os.path.join(self.folder, name.split('.')[0] + '.json')
                      for name in freezing.FITTED}
        for file in self.files.values():
            self.write(file, {'simulated': False, 'numbers': [1, 2]})
        self.settings = sim_settings({'run.purpose': 'main', **self.files})

    def write(self, file, contents):
        with open(file, 'w') as f:
            json.dump(contents, f)

    def frozen(self, settings=None):
        file = freeze(settings or self.settings, 'v1', os.path.join(self.folder, 'frozen'))
        return self.settings.changed({'run.frozen_file': file})

    def test_main_trial_runs_with_frozen_settings_and_logs_the_version(self):
        self.assertEqual(check_ready_to_fly(self.frozen())['version'], 'v1')

    def test_main_trial_refuses_unfrozen_settings(self):
        with self.assertRaisesRegex(NotFrozen, 'frozen_file'):
            check_ready_to_fly(self.settings)

    def test_main_trial_refuses_any_change_after_the_freeze(self):
        ready = self.frozen()
        for name, value in (('learning.max_lean_deg', 6.0), ('pid.speed_kp', 26.0),
                            ('warning_response.hold_ms', 301), ('estimator.kind', 'network'),
                            ('warning.detect_above_m_s', 0.9), ('warning.radio_hop_ms', 30),
                            ('gusts.G-fast.reference_strength_m_s', 2.5),
                            ('gusts.G-slow.open_ms', 700), ('run.fan_percent', 41),
                            ('run.path', 'circle'), ('paths.speed_m_s', 0.2),
                            ('flight.aim_ahead_s', 0.4), ('run.warning_route', 'drone_to_drone'),
                            ('battery.min_usable_v', 3.5), ('analysis.window_s', 3.0),
                            ('analysis.predicted_crossing_ms', 300), ('warning.front_speed_share', 0.6),
                            ('paths.across_length_m', 0.4), ('run.scout_moves', False),
                            ('gust_schedule.flaps_open_at_lap_share', 0.5)):
            with self.assertRaisesRegex(NotFrozen, name):
                check_ready_to_fly(ready.changed({name: value}))
        self.write(self.files['learning.fitted_file'], {'simulated': False, 'numbers': [1, 3]})
        with self.assertRaisesRegex(NotFrozen, 'learning.fitted_file'):
            check_ready_to_fly(ready)

    def test_the_helix_is_never_frozen_for_the_main_tests(self):
        helix = self.settings.changed({'run.path': 'helix'})
        with self.assertRaisesRegex(NotFrozen, 'helix.*line, circle, ellipse'):
            self.frozen(helix)
        self.frozen(helix.changed({'paths.main_test_paths': ['line', 'helix']}))

    def test_the_line_across_the_wind_is_not_frozen_until_the_team_adds_it(self):
        with self.assertRaisesRegex(NotFrozen, 'run.path is across'):
            self.frozen(self.settings.changed({'run.path': 'across'}))

    def test_only_travel_times_the_main_trials_use_are_frozen(self):
        unknown = 'unknown: not measured'
        ready = self.frozen(self.settings.changed({'gusts.G-med.travel_time_near_ms': unknown}))
        with self.assertRaisesRegex(NotFrozen, 'G-slow.travel_time_near_ms'):
            check_ready_to_fly(ready.changed({'gusts.G-slow.travel_time_near_ms': 610}))
        with self.assertRaises(SettingUnknown):
            what_to_freeze(ready.changed({'gusts.G-slow.travel_time_near_ms': unknown}))

    def test_run_choices_may_change_after_the_freeze(self):
        ready = self.frozen()
        for test in ('T1', 'T2', 'T6'):
            check_ready_to_fly(ready.changed({'run.test': test, 'run.gust_type': 'G-slow',
                                              'run.spacing': 'near', 'run.added_delay_ms': 200}))

    def test_an_edited_frozen_file_is_refused(self):
        ready = self.frozen()
        with open(ready.get('run.frozen_file')) as f:
            contents = json.load(f)
        contents['settings']['learning.max_lean_deg'] = 9.0
        self.write(ready.get('run.frozen_file'), contents)
        with self.assertRaisesRegex(NotFrozen, 'changed after'):
            check_ready_to_fly(ready.changed({'learning.max_lean_deg': 9.0}))

    def test_a_version_can_not_be_written_twice(self):
        self.frozen()
        with self.assertRaises(FileExistsError):
            self.frozen()

    def test_unknown_or_missing_numbers_can_not_be_frozen(self):
        with self.assertRaises(Exception) as caught:
            self.frozen(self.settings.changed({'learning.learn_rate': 'unknown: tune it'}))
        self.assertIn('not known yet', str(caught.exception))
        # The plan wants the predicted crossing written down before the main tests.
        with self.assertRaises(SettingUnknown):
            self.frozen(self.settings.changed(
                {'analysis.predicted_crossing_ms': 'unknown: work it out'}))
        with self.assertRaisesRegex(NotFrozen, 'nothing to freeze'):
            self.frozen(self.settings.changed({'estimator.fitted_file': 'none'}))

    def test_numbers_from_pretend_data_never_fly(self):
        self.write(self.files['learning.fitted_file'], {'simulated': True})
        for purpose in ('practice', 'calibration'):
            for test, refused in (('T1', False), ('T4', True), ('T6', True)):
                settings = self.settings.changed({'run.purpose': purpose, 'run.test': test})
                if refused:
                    with self.assertRaisesRegex(NotFrozen, 'pretend data'):
                        check_ready_to_fly(settings)
                else:
                    self.assertIsNone(check_ready_to_fly(settings))
        with self.assertRaisesRegex(NotFrozen, 'pretend data'):
            check_ready_to_fly(self.frozen().changed({'run.test': 'T1'}))

    def test_wrong_purpose_is_refused(self):
        with self.assertRaises(SettingWrong):
            check_ready_to_fly(self.settings.changed({'run.purpose': 'Main'}))


class WholeGustTest(unittest.TestCase):
    """Our controllers inside the simulator. This tests the code, not how well it flies."""

    def check(self, test):
        with tempfile.TemporaryDirectory() as folder:
            settings = sim_settings({'run.test': test, 'run.path': 'circle'})
            log, follower, _ = fly(settings, folder, pretend_fit())
            gust = read(log, 'gusts')[0]
            events = {row['event']: row for row in read(log, 'events')}
            self.assertEqual(gust['valid'], '1')
            settled = float(gust['flap_command_shared_us']) - float(
                events['controller_reset']['arrival_time_shared_us'])
            self.assertGreaterEqual(settled, 3e6)
            self.assertNotIn('learning_off', events)
            self.assertEqual(gust['learning_off_reason'], '')
            self.assertEqual(gust['learned_moved_at_gust'] != '', test in ('T4', 'T5', 'T6'))
            start = float(gust['flap_switch_shared_us'])
            off = [abs(float(r['x_m']) - float(r['command_x_m'])) for r in read(log, 'samples')
                   if r['drone'] == 'follower' and float(r['sender_time_shared_us']) > start - 1e6]
            self.assertLess(max(off), 0.30)
            self.assertTrue(all(r['acc_x_g'] and r['gyro_x_deg_s'] for r in read(log, 'samples')))

    def test_pid(self):
        for test in ('T1', 'T2', 'T3'):
            with self.subTest(test):
                self.check(test)

    def test_learning(self):
        for test in ('T4', 'T5', 'T6'):
            with self.subTest(test):
                self.check(test)


class SafetyTest(unittest.TestCase):

    def test_control_and_estimator_can_not_reach_hardware(self):
        files = glob.glob(os.path.join(REPO, 'control', '*.py')) + glob.glob(
            os.path.join(REPO, 'estimator', '*.py'))
        self.assertGreater(len(files), 8)
        for file in files:
            with open(file) as f:
                self.assertNotRegex(f.read(), r'(?m)^\s*(import|from)\s+(cflib|serial|usb|socket)')

    def test_the_wind_estimate_never_commands_the_drone(self):
        files = glob.glob(os.path.join(REPO, 'warning', 'drone_app', 'src', 'wind_*.c'))
        self.assertEqual(len(files), 2)
        for file in files:
            with open(file) as f:
                self.assertNotRegex(f.read(), r'(?i)commander|setpoint|motorsSet|paramSet|supervisor')


class PretendTrainingTests(unittest.TestCase):
    def test_makes_only_the_missing_file(self):
        """A gust session leaves learning.json there without wind.json."""
        with tempfile.TemporaryDirectory() as out:
            os.mkdir(os.path.join(out, 'fitted'))
            files = [os.path.join(out, 'fitted', n + '.json') for n in ('learning', 'wind')]
            with open(files[0], 'w') as f:
                json.dump('from the session', f)
            with mock.patch.object(pretend_gust, 'pretend_training',
                                   return_value=({'new': 1}, {'wind': 1})), \
                    mock.patch.object(pretend_gust, 'fly', return_value=('x', 0, 0)) as flown, \
                    contextlib.redirect_stdout(io.StringIO()):
                pretend_gust.main(['--out', out])
            self.assertEqual(flown.call_args.args[2:], ('from the session', {'wind': 1}))


if __name__ == '__main__':
    unittest.main()
