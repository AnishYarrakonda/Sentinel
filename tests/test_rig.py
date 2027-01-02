"""Tests for the fan wall and gust code. No hardware is touched.

The two board programs are tested for real: the Arduino one is compiled for
this computer, and the Pico one runs with a pretend 'machine' module.
"""

import collections
import contextlib
import glob
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, REPO)

from rig.bench import Console, one_fan  # noqa: E402
from rig.boards import ARDUINO, which_board  # noqa: E402
from rig.patterns import all_fans, fan_speeds, fans_by_pico  # noqa: E402
from rig.plan import GustPlan, conditions, make_plan, wait_s  # noqa: E402
from rig.pretend import PretendFlight, PretendRig, sim_settings  # noqa: E402
from rig.run import main, person_says, pretend_session  # noqa: E402
from rig.session import GustRunner, NoDrones, check_before_start  # noqa: E402
from rig.wind_map import WindMap, points  # noqa: E402
from rig.wind_map import check_before_start as check_wind_map, main as wind_map_main  # noqa: E402
from rig.wind_map import real_map as real_wind_map  # noqa: E402
from rig.wind_sensor import RevP, WindLog, flat_since, gust_reaches, sensor_spot  # noqa: E402
from shared.gust_log import RunLog, next_run_name, read  # noqa: E402
from shared.settings import SettingUnknown, SettingWrong, load  # noqa: E402
from shared.warning import hold_before_sending_ms, unpack  # noqa: E402


class FolderTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def plan(self, gusts, name='plan.json', used_for='pretend', seed=1):
        """A small plan from a list such as [('T3', 'G-fast')]."""
        return GustPlan.create(os.path.join(self.folder, name), {
            'kind': 'main', 'used_for': used_for, 'random_seed': seed, 'blocks': 1,
            'gusts': [{'planned_number': n, 'block_number': 1, 'test': test, 'gust_type': gust,
                       'added_delay_ms': 0, 'spacing': 'main'}
                      for n, (test, gust) in enumerate(gusts, 1)]})


class PatternTest(unittest.TestCase):

    def test_patterns_match_the_plan_and_the_wall(self):
        settings = sim_settings()
        self.assertEqual(set(settings.names('fan_patterns')), set(settings.get('fans.patterns')))
        for name in settings.names('fan_patterns'):
            speeds = fan_speeds(settings, name, 60)
            self.assertEqual(list(speeds), all_fans(settings))
            self.assertEqual(len(speeds), 35)
        count = lambda name: sum(p > 0 for p in fan_speeds(settings, name, 60).values())
        self.assertEqual([count(n) for n in ('all_on', 'half_on', 'top_rows', 'bottom_rows')],
                         [35, 18, 14, 14])
        self.assertIn(count('diagonals'), (17, 18))
        self.assertNotEqual(fan_speeds(settings, 'half_on', 60),
                            fan_speeds(settings, 'diagonals', 60))

    def test_lopsided_gust_turns_off_the_bottom_two_rows(self):
        settings = sim_settings()
        speeds = fan_speeds(settings, 'all_on', 60, settings.get('gusts.G-asym.rows_off'))
        self.assertEqual({fan[:2] for fan, percent in speeds.items() if percent == 0},
                         {'R4', 'R5'})

    def test_fans_off_need_the_one_fan_check(self):
        with self.assertRaises(SettingUnknown):
            fan_speeds(load(), 'top_rows', 60)
        with self.assertRaisesRegex(SettingWrong, 'does not stop'):
            fan_speeds(sim_settings({'fans.stops_at_zero': False}), 'top_rows', 60)
        fan_speeds(load(), 'all_on', 60)      # needs no fan to be off

    def test_every_fan_has_one_pico(self):
        fans = [fan for fans in fans_by_pico(load()).values() for fan in fans]
        self.assertEqual(sorted(fans), sorted(all_fans(load())))


class PlanTest(FolderTest):

    def test_every_block_holds_every_condition_once(self):
        settings = sim_settings()
        for kind, size, total in (('main', 18, 1440), ('main_with_delays', 26, 2080),
                                  ('spacing', 3, 240)):
            with self.subTest(kind):
                gusts = make_plan(settings, kind)['gusts']
                self.assertEqual(len(gusts), total)
                same = lambda g: (g['test'], g['gust_type'], g['added_delay_ms'], g['spacing'])
                for block in range(1, 81):
                    found = [same(g) for g in gusts if g['block_number'] == block]
                    self.assertEqual(sorted(found), sorted(conditions(settings, kind)))
                    self.assertEqual(len(found), size)
                orders = {tuple(same(g) for g in gusts[i:i + size]) for i in range(0, total, size)}
                self.assertGreater(len(orders), 5)       # really shuffled

    def test_the_kinds_add_up_to_the_approved_total(self):
        settings = sim_settings()
        needed = settings.group('gusts_needed')
        sizes = {kind: len(conditions(settings, kind)) * needed['per_condition']
                 for kind in ('main', 'main_with_delays', 'spacing')}
        self.assertEqual(sizes['main'], needed['main'])
        self.assertEqual(sizes['main_with_delays'], needed['main'] + needed['delay_sweep'])
        self.assertEqual(sizes['main_with_delays'] + sizes['spacing'], needed['total'])

    def test_tuning_gust_is_never_in_a_main_test(self):
        self.assertNotIn('G-med', {c[1] for c in conditions(sim_settings(), 'main_with_delays')})

    def test_same_seed_same_order(self):
        settings = sim_settings()
        self.assertEqual(make_plan(settings, 'main', 3, 7), make_plan(settings, 'main', 3, 7))
        self.assertNotEqual(make_plan(settings, 'main', 3, 7)['gusts'],
                            make_plan(settings, 'main', 3, 8)['gusts'])

    def test_one_controller_at_a_time(self):
        settings = sim_settings({'gust_schedule.one_controller_at_a_time': True})
        gusts = make_plan(settings, 'main', 20)['gusts']
        starts = set()
        for i in range(0, len(gusts), 9):
            nine = {settings.get('tests.%s.controller' % g['test']) for g in gusts[i:i + 9]}
            self.assertEqual(len(nine), 1)
            if i % 18 == 0:
                starts |= nine
        self.assertEqual(starts, {'pid', 'learning'})    # neither one always goes first

    def test_waits_are_random_from_8_to_14_s(self):
        settings = sim_settings()
        waits = [wait_s(settings, 1, n, 1) for n in range(1, 2001)]
        self.assertTrue(8 <= min(waits) < 8.1 and 13.9 < max(waits) <= 14)
        self.assertAlmostEqual(sum(waits) / len(waits), 11, delta=0.15)
        self.assertNotEqual(wait_s(settings, 1, 5, 1), wait_s(settings, 1, 5, 2))

    def test_wrong_block_size_stops(self):
        with self.assertRaisesRegex(SettingWrong, 'block_size'):
            conditions(sim_settings({'gust_schedule.block_size': 10}), 'main')

    def test_approved_cut_of_the_reference_delays(self):
        cut = {'gust_schedule.delay_sweep_reference_ms': []}
        with self.assertRaises(SettingWrong):
            conditions(sim_settings(cut), 'main_with_delays')
        cut['gust_schedule.main_with_delays_block_size'] = 24
        self.assertEqual(len(conditions(sim_settings(cut), 'main_with_delays')), 24)

    def test_delay_gust_has_to_be_picked_first(self):
        with self.assertRaises(SettingUnknown):
            conditions(load(), 'main_with_delays')

    def test_plan_file_is_never_overwritten_and_picks_up_where_it_was(self):
        plan = self.plan([('T1', 'G-fast'), ('T2', 'G-fast')])
        with self.assertRaises(FileExistsError):
            self.plan([('T1', 'G-fast')])
        plan.note(1, 'run', 1, None)
        again = GustPlan(plan.file)
        self.assertEqual(again.next()['planned_number'], 2)
        with self.assertRaises(SettingWrong):
            again.redo(1, 'I did not like it')
        with self.assertRaises(SettingWrong):
            again.redo(2, 'tilt_limit')                  # not done yet
        again.redo(1, 'tilt_limit')
        gust = GustPlan(plan.file).next()
        self.assertEqual(gust['planned_number'], 1)
        self.assertEqual(GustPlan(plan.file).attempt(gust), 2)

    def test_finding_the_next_gust_stays_fast_when_the_plan_is_nearly_full(self):
        # The boards stop themselves after 1 s of silence, so a slow search could trip that.
        plan = self.plan([('T1', 'G-fast')] * 2080)
        with open(plan.progress_file, 'w') as f:
            f.write('planned_number,run_name,gust_number,valid,discard_reason\n')
            f.writelines('%d,run,%d,1,\n' % (n, n) for n in range(1, 2080))
        plan = GustPlan(plan.file)
        start = time.perf_counter()
        gust = plan.next()
        self.assertLess(time.perf_counter() - start, 0.05)
        self.assertEqual(gust['planned_number'], 2080)


class SessionTest(FolderTest):
    """Whole pretend sessions."""

    def make(self, gusts, flight=None, simulated=True, used_for='pretend', **changes):
        settings = sim_settings({k.replace('__', '.'): v for k, v in changes.items()})
        self.pretend = PretendRig(settings)
        self.world, self.rig = self.pretend.world, self.pretend.rig
        self.flight = flight or PretendFlight(self.world)
        self.plan_used = self.plan(gusts, 'plan%d.json' % len(os.listdir(self.folder)), used_for)
        log = RunLog(self.folder, '2027-01-02_SIM-x_run%02d' % len(os.listdir(self.folder)),
                     settings)
        self.addCleanup(log.close)
        self.said = []
        self.runner = GustRunner(settings, self.rig, self.world, self.flight, log,
                                 self.plan_used, simulated, say=self.said.append)
        return self.runner

    def rows(self, name='gusts'):
        self.runner.log.close()
        return read(self.runner.log.folder, name)

    def assertAllStopped(self):
        self.world.run_for(200_000)
        self.assertEqual(self.pretend.wall.running(), 0)
        self.assertEqual(self.pretend.flaps_open(), 0)

    def when(self, delay_s, action):
        self.world.after(delay_s * 1e6, action)

    def at_gust(self, delay_ms, action):
        """Do something this long after the first gust command."""
        start = self.rig.start_gust

        def start_and_plan(open_ms):
            self.rig.start_gust = start
            self.world.after(delay_ms * 1000, action)
            start(open_ms)
        self.rig.start_gust = start_and_plan

    # ---------- everything goes right ----------

    def test_one_whole_block_from_start_to_stop(self):
        runner, reason, missing, pretend, _, folder = pretend_session(
            sim_settings(), 18, self.folder)
        self.assertEqual((reason, missing, runner.good), ('finished', [], 18))
        self.assertEqual((pretend.wall.running(), pretend.flaps_open()), (0, 0))
        rows = read(folder, 'gusts')
        self.assertEqual([row['gust_number'] for row in rows], [str(n) for n in range(1, 19)])
        self.assertEqual(collections.Counter(row['test'] for row in rows),
                         {'T%d' % n: 3 for n in range(1, 7)})
        for row in rows:
            self.assertEqual((row['valid'], row['simulated'], row['discard_reason']),
                             ('1', '1', ''))
            self.assertTrue(8 <= float(row['wait_s']) <= 14)
            self.assertAlmostEqual(float(row['flap_opening_ms']), 80, delta=2)
            self.assertEqual(row['warning_sent_shared_us'] != '', row['warning'] == 'reference')
            self.assertEqual(int(row['hub1_rpm']) == 0, row['gust_type'] == 'G-asym')
        self.assertIsNone(runner.plan.next())

    def test_the_wait_starts_only_when_the_fans_are_steady(self):
        runner = self.make([('T1', 'G-asym'), ('T1', 'G-fast')])
        runner.run(2)
        settle_us = 4e6 + 2e6        # fans.settle_s and the steady window
        rows = self.rows()
        gap = (float(rows[1]['flap_command_shared_us']) - float(rows[0]['flap_command_shared_us']))
        self.assertGreater(gap, settle_us + float(rows[1]['wait_s']) * 1e6 + 4e6)

    def test_rehearsal_without_drones(self):
        """With no drones, the numbers only a flight needs may still be unknown."""
        unknown = 'unknown: not measured'
        runner = self.make([('T3', 'G-fast')], NoDrones(), used_for='rehearsal',
                           warning__radio_hop_ms=unknown, run__scout_battery_id=unknown,
                           **{'gusts__G-fast__travel_time_main_ms': unknown})
        self.assertEqual(runner.run(1), ('finished', []))
        self.assertEqual(self.rows()[0]['warning_sent_shared_us'], '')

    def test_hubs_can_run_the_fans_until_the_picos_are_wired(self):
        runner = self.make([('T1', 'G-fast')], fans__speed_from='hubs')
        self.assertEqual(runner.run(1), ('finished', []))
        self.assertAllStopped()
        with self.assertRaisesRegex(SettingWrong, 'needs the Picos'):
            self.make([('T1', 'G-asym')], fans__speed_from='hubs')

    # ---------- who may see the flap switch ----------

    def told_during_gust(self, test, **changes):
        """What the flight side was told between "drones ready" and the end of the window."""
        runner = self.make([(test, 'G-slow')], **changes)
        self.assertEqual(runner.run(1)[0], 'finished')
        row = self.rows()[0]
        over = next(when for when, what, _ in self.flight.told if what == 'gust_over')
        window_end = float(row['flap_switch_shared_us']) + 4e6
        self.assertGreater(over, window_end)
        ready = [when for when, what, _ in self.flight.told if what == 'get_ready'][-1]
        return ([(when, what, data) for when, what, data in self.flight.told
                 if ready < when < over], row)

    def test_only_the_reference_warning_ever_hears_about_the_flap_switch(self):
        for test in ('T1', 'T2', 'T4', 'T5'):
            with self.subTest(test):
                self.assertEqual(self.told_during_gust(test)[0], [])
        for test in ('T3', 'T6'):
            with self.subTest(test):
                told, _ = self.told_during_gust(test)
                self.assertEqual([what for _, what, _ in told], ['send_reference'] * 2)

    def test_other_tests_get_the_same_words_whatever_the_flaps_do(self):
        """Slower flaps move the switch time. Before the window ends, nothing else may change."""
        for test in ('T1', 'T2', 'T4', 'T5'):
            heard = []
            for opening in (40, 95):
                self.make([(test, 'G-slow')], sim__flap_opening_ms=opening).run(1)
                heard.append([(when, what, data) for when, what, data in self.flight.told
                              if what != 'gust_over'])
            self.assertEqual(heard[0], heard[1])

    def test_nothing_told_before_the_gust_gives_away_when_it_comes(self):
        self.told_during_gust('T5')
        for _, what, details in self.flight.told:
            if what == 'get_ready':
                self.assertEqual(set(details), {'gust_number', 'test', 'controller', 'warning',
                                                'gust_type', 'spacing', 'added_delay_ms'})

    def test_no_listener_is_left_behind_after_a_reference_gust(self):
        self.make([('T3', 'G-fast'), ('T1', 'G-fast')]).run(2)
        sent = [when for when, what, _ in self.flight.told if what == 'send_reference']
        second = [when for when, what, _ in self.flight.told if what == 'get_ready'][-1]
        self.assertEqual(len(sent), 2)
        self.assertLess(max(sent), second)
        self.assertIsNone(self.rig.on_switch)

    def test_reference_warning_is_early_and_right(self):
        told, row = self.told_during_gust('T3')
        first, second = unpack(told[0][2]), unpack(told[1][2])
        switch_us = float(row['flap_switch_shared_us'])
        self.assertAlmostEqual(first.hit_time_ms, switch_us / 1000, delta=5)
        self.assertLess(told[0][0] - switch_us, 25_000)  # while the gust is still blowing
        self.assertEqual((first.duration_ms, first.is_update), (None, False))
        self.assertTrue(second.is_update)
        self.assertAlmostEqual(second.duration_ms, 720, delta=5)
        self.assertEqual(first.gust_number, 1)

    def test_reference_uses_the_travel_time_of_its_own_gust_type(self):
        told, _ = self.told_during_gust('T3', **{'gusts__G-slow__travel_time_main_ms': 750,
                                                 'gusts__G-fast__travel_time_main_ms': 500,
                                                 # only for the scout: this speed is measured
                                                 'warning__front_speed_share': 0.5})
        for _, _, data in told:
            self.assertAlmostEqual(unpack(data).travel_speed_m_s, 2.25 / 0.750, delta=0.01)

    def test_reference_waits_one_radio_hop(self):
        times = []
        for hop in (0, 40):
            told, row = self.told_during_gust('T3', warning__radio_hop_ms=hop)
            times.append(told[0][0] - float(row['flap_switch_shared_us']))
        self.assertAlmostEqual(times[1] - times[0], 40_000, delta=3000)
        settings = sim_settings()
        self.assertEqual(hold_before_sending_ms(settings, 'reference'), 9)
        self.assertEqual(hold_before_sending_ms(settings, 'scout'), 0)
        direct = settings.changed({'run.warning_route': 'drone_to_drone'})
        self.assertEqual(hold_before_sending_ms(direct, 'reference'), 0)
        self.assertEqual(hold_before_sending_ms(direct, 'scout'), 9)

    # ---------- gusts that don't count ----------

    def test_gust_without_a_switch_time_is_thrown_out_and_done_again(self):
        runner = self.make([('T1', 'G-fast'), ('T2', 'G-fast')])
        real_get = self.world.settings.get
        stuck = {'now': True}
        self.world.settings.get = lambda name: (
            stuck['now'] if name == 'sim.flaps_stuck' else real_get(name))
        self.at_gust(3000, lambda: stuck.update(now=False))
        self.assertEqual(runner.run(2), ('finished', []))
        rows = self.rows()
        self.assertEqual([(r['test'], r['valid'], r['discard_reason']) for r in rows],
                         [('T1', '0', 'flap_switch_missing'), ('T1', '1', ''), ('T2', '1', '')])
        self.assertEqual(rows[0]['flap_switch_shared_us'], '')
        self.assertEqual({r['block_number'] for r in rows}, {'1'})
        self.assertNotEqual(rows[0]['wait_s'], rows[1]['wait_s'])

    def test_flaps_stuck_twice_ends_the_session(self):
        runner = self.make([('T3', 'G-fast')] * 5, sim__flaps_stuck=True)
        reason, missing = runner.run(5)
        self.assertIn('2 gusts in a row had no flap switch time', reason)
        self.assertEqual([r['valid'] for r in self.rows()], ['0', '0'])
        self.assertFalse([t for t in self.flight.told if t[1] == 'send_reference'])
        self.assertAllStopped()

    def test_a_flight_rule_can_throw_a_gust_out(self):
        runner = self.make([('T1', 'G-fast')] * 2)
        fields = self.flight.log_fields
        self.flight.log_fields = lambda: fields() | (
            {'discard_reason': 'tilt_limit'} if runner.gust_number == 1 else {})
        runner.run(2)
        self.assertEqual([r['discard_reason'] for r in self.rows()], ['tilt_limit', '', ''])

    def test_only_rig_problems_in_a_row_end_the_session(self):
        """A drone 16 cm off its spot, again and again, says nothing about the rig."""
        runner = self.make([('T1', 'G-fast')] * 2)
        fields = self.flight.log_fields
        self.flight.log_fields = lambda: fields() | (
            {'discard_reason': 'off_spot_before_gust'} if runner.gust_number <= 4 else {})
        self.assertEqual(runner.run(2), ('finished', []))
        self.assertEqual([r['discard_reason'] for r in self.rows()],
                         ['off_spot_before_gust'] * 4 + ['', ''])

    def test_a_working_switch_in_between_starts_the_count_again(self):
        """Stuck, then off its spot with working flaps, then stuck: not two in a row."""
        runner = self.make([('T1', 'G-fast')])
        real_get, fields = self.world.settings.get, self.flight.log_fields
        self.world.settings.get = lambda name: (
            runner.gust_number in (1, 3) if name == 'sim.flaps_stuck' else real_get(name))
        self.flight.log_fields = lambda: fields() | (
            {'discard_reason': 'off_spot_before_gust'} if runner.gust_number == 2 else {})
        self.assertEqual(runner.run(1), ('finished', []))
        self.assertEqual([r['discard_reason'] for r in self.rows()],
                         ['flap_switch_missing', 'off_spot_before_gust', 'flap_switch_missing', ''])

    def test_flight_side_can_not_change_what_was_tested(self):
        runner = self.make([('T1', 'G-fast')])
        self.flight.log_fields = lambda: {'test': 'T6'}
        with contextlib.redirect_stderr(io.StringIO()):
            reason, _ = runner.run(1)
        self.assertIn('may not change test', reason)
        self.assertAllStopped()

    # ---------- every way to stop ----------

    def test_person_presses_enter_while_waiting_and_during_a_gust(self):
        for during_gust in (False, True):
            with self.subTest(during_gust=during_gust):
                runner = self.make([('T1', 'G-slow')])
                if during_gust:
                    self.at_gust(300, self.rig.person_stops)
                else:
                    self.when(12, self.rig.person_stops)
                reason, missing = runner.run(1)
                self.assertEqual((reason, missing), ('someone pressed ENTER', []))
                self.assertAllStopped()
                self.assertEqual(self.rows()[0]['discard_reason'], 'stopped_early')

    def test_second_press_does_not_disturb_the_stop(self):
        runner = self.make([('T1', 'G-slow')])
        self.at_gust(300, self.rig.person_stops)
        self.at_gust(300, lambda: self.world.after(20_000, self.rig.person_stops))
        self.at_gust(300, self.rig.person_stops)
        self.assertEqual(runner.run(1)[1], [])
        self.assertAllStopped()

    def test_flaps_close_and_fans_stop_before_anything_is_written(self):
        runner = self.make([('T1', 'G-slow')])
        self.at_gust(300, self.rig.person_stops)
        seen = []
        self.flight.gust_over = lambda *_: seen.append(self.pretend.wall.running())
        runner.run(1)
        self.assertEqual(seen, [0])

    def test_landing_drone_stops_the_rig(self):
        for during_gust in (False, True):
            runner = self.make([('T1', 'G-slow')])
            land = lambda: setattr(self.flight, 'ready', False)
            self.at_gust(300, land) if during_gust else self.when(12, land)
            self.assertEqual(runner.run(1), ('a drone is landing', []))
            self.assertAllStopped()

    def test_pulled_out_cable_stops_every_board(self):
        for name in (ARDUINO, 'pico 1', 'pico 2', 'pico 3'):
            for during_gust in (False, True):
                with self.subTest(name, during_gust=during_gust):
                    runner = self.make([('T3', 'G-slow')])
                    pull = lambda: self.pretend.unplugged.add(name)
                    self.at_gust(200, pull) if during_gust else self.when(12, pull)
                    reason, missing = runner.run(1)
                    self.assertNotEqual(reason, 'finished')
                    self.assertEqual(missing, [name])    # a person has to be told
                    self.world.run_for(1_200_000)        # its own 1 second stop
                    self.assertAllStopped()

    def test_frozen_computer_every_board_stops_itself(self):
        runner = self.make([('T1', 'G-slow')])

        def freeze():
            self.pretend.unplugged.update(self.pretend.boards)
            self.rig.watching = False
        self.at_gust(100, freeze)
        with mock.patch.object(self.rig, 'stop_everything', lambda: []):
            runner.run(1)
        self.world.run_for(1_200_000)
        self.assertAllStopped()

    def test_board_that_reports_a_fault_restarts_or_refuses(self):
        for line in ('FAULT,SWITCH_TIMEOUT', 'FAULT,QUIET', 'ERR,RANGE',
                     'INFO,SENTINEL rig_controller v1.3 ready'):
            with self.subTest(line):
                runner = self.make([('T1', 'G-fast')])
                self.when(12, lambda: self.pretend.boards[ARDUINO].reply(line))
                reason, missing = runner.run(1)
                self.assertNotEqual(reason, 'finished')
                self.assertEqual(missing, [])
                self.assertAllStopped()

    def test_slow_gust_with_stuck_flaps_is_a_fault(self):
        runner = self.make([('T1', 'G-slow')], sim__flaps_stuck=True)
        self.assertIn('FAULT,SWITCH_TIMEOUT', runner.run(1)[0])
        self.assertEqual(self.rows()[0]['discard_reason'], 'flap_switch_missing')
        self.assertAllStopped()

    def test_mistake_in_our_code_and_ctrl_c_still_stop_everything(self):
        for error, words in ((ZeroDivisionError(), 'mistake in our code'),
                             (KeyboardInterrupt(), 'Ctrl-C')):
            runner = self.make([('T1', 'G-slow')])
            self.at_gust(300, mock.Mock(side_effect=error))
            with contextlib.redirect_stderr(io.StringIO()):
                reason, missing = runner.run(1)
            self.assertIn(words, reason)
            self.assertEqual(missing, [])
            self.assertAllStopped()

    def test_fans_that_never_get_steady_stop_the_session(self):
        runner = self.make([('T1', 'G-fast')])
        wobble = iter(range(10 ** 6))
        self.pretend.boards[ARDUINO]._hub_rpms = lambda: [1000 + 500 * (next(wobble) % 2)] * 3
        self.assertIn('steady', runner.run(1)[0])
        self.assertAllStopped()

    # ---------- refuses to start ----------

    def test_real_boards_refuse_during_the_safety_hold(self):
        self.assertFalse(load().get('fans.full_wall_allowed'))
        with self.assertRaisesRegex(SettingWrong, 'SAFETY HOLD'):
            self.make([('T1', 'G-fast')], NoDrones(), simulated=False, used_for='rehearsal')

    def test_plans_for_flights_rehearsals_and_pretending_do_not_mix(self):
        with self.assertRaisesRegex(SettingWrong, 'This plan is for flight'):
            self.make([('T1', 'G-fast')], used_for='flight')

    def test_unknown_numbers_stop_it_before_a_fan_turns(self):
        for name in ('fans__settle_s', 'run__fan_percent', 'gusts__G-fast__travel_time_main_ms',
                     'warning__radio_hop_ms'):
            with self.subTest(name), self.assertRaises(SettingUnknown):
                self.make([('T1', 'G-fast'), ('T3', 'G-fast')], **{name: 'unknown: x'})
            self.assertEqual(self.pretend.wall.running(), 0)

    def test_command_line_is_pretend_unless_asked(self):
        with contextlib.redirect_stdout(io.StringIO()) as screen:
            main(['--gusts', '1', '--out', self.folder])
        self.assertIn('SIMULATED SESSION', screen.getvalue())
        plan = self.plan([('T1', 'G-fast')], used_for='rehearsal')
        with self.assertRaisesRegex(SystemExit, 'SAFETY HOLD'):
            main(['--real', '--plan', plan.file])

    def test_only_go_means_go(self):
        for typed in ('', 'yes', 'go!', 'g', 'gogo'):
            self.assertFalse(person_says('go', '', lambda _: typed))
        self.assertTrue(person_says('go', '', lambda _: ' GO '))
        self.assertFalse(person_says('go', '', mock.Mock(side_effect=EOFError)))


class WindSensorTest(FolderTest):
    """A reading we can't trust must never look like calm air."""

    def session(self, gusts=(('T1', 'G-fast'),), sensor='fine', later=None, **changes):
        """Run a pretend session. later=(seconds, new state) breaks the sensor on the way."""
        settings = sim_settings({'wind_sensor.kind': 'rev_p'} | {
            k.replace('__', '.'): v for k, v in changes.items()})
        pretend = PretendRig(settings)
        board = pretend.boards[ARDUINO]
        board.wind_sensor = sensor
        if later:
            pretend.world.after(later[0] * 1e6, lambda: setattr(board, 'wind_sensor', later[1]))
        flight = PretendFlight(pretend.world)
        number = len(os.listdir(self.folder))
        log = RunLog(self.folder, '2027-01-02_SIM-wind_run%02d' % number, settings)
        self.addCleanup(log.close)
        said = []
        runner = GustRunner(settings, pretend.rig, pretend.world, flight, log,
                            self.plan(gusts, 'plan%d.json' % number), True, say=said.append)
        self.assertEqual(runner.run(len(gusts)), ('finished', []))
        log.close()
        return [read(log.folder, name) for name in ('gusts', 'wind', 'wind_raw')], said, flight

    def around(self, gust, wind, start_s, end_s):
        """Readings from start_s to end_s after the flaps were told to open."""
        told = float(gust['flap_command_shared_us'])
        return [row for row in wind if row['gust_number'] == gust['gust_number']
                and start_s <= (float(row['sensor_time_shared_us']) - told) / 1e6 < end_s]

    def test_every_gust_has_its_wind_from_before_until_the_window_ends(self):
        (gusts, wind, raw), said, _ = self.session([('T1', 'G-fast'), ('T3', 'G-slow')])
        self.assertFalse([line for line in said if 'WARNING' in line])
        self.assertEqual(len(wind), len(raw))
        for gust in gusts:
            before = self.around(gust, wind, -1, 0)
            self.assertAlmostEqual(len(before), 100, delta=2)
            self.assertLess(sum(float(r['wind_m_s']) for r in before) / 100, 0.1)
            during = self.around(gust, wind, 0, 4)
            self.assertAlmostEqual(len(during), 400, delta=3)
            self.assertGreater(max(float(r['wind_m_s']) for r in during), 1.0)
            # On the flaps' clock: the wind gets 0.75 m far in 0.3 s, here at 2.5 m/s
            arrived = next(float(r['sensor_time_shared_us']) for r in during
                           if float(r['wind_m_s']) > 0.5)
            self.assertAlmostEqual((arrived - float(gust['flap_command_shared_us'])) / 1e6,
                                   0.35, delta=0.06)
        spot = {(r['x_m'], r['y_m'], r['z_m']) for r in wind}
        self.assertEqual(spot, {('0.0', '0.2', '0.9')})

    def test_broken_sensor_is_missing_and_never_calm(self):
        for state, problem in (('unplugged', 'not connected'), ('unpowered', 'temperature'),
                               ('stuck', 'stuck')):
            with self.subTest(state):
                (gusts, wind, raw), said, _ = self.session(sensor=state)
                self.assertGreater(len(wind), 1000)
                self.assertEqual({r['wind_m_s'] for r in wind}, {''})
                self.assertTrue(all(problem in r['problem'] for r in raw))
                self.assertTrue([line for line in said if 'can not count' in line])
                self.assertEqual(gusts[0]['valid'], '1')     # the analysis decides, not this

    def test_sensor_that_gets_stuck_during_the_wait(self):
        (gusts, wind, _), said, _ = self.session(later=(12, 'stuck'))
        self.assertTrue(any(r['wind_m_s'] for r in wind))
        self.assertEqual({r['wind_m_s'] for r in self.around(gusts[0], wind, -1, 4)}, {''})
        self.assertIn('stuck', said[-1])

    def test_no_sensor_says_so_and_leaves_the_file_empty(self):
        (_, wind, raw), said, _ = self.session(wind_sensor__kind='none')
        self.assertEqual((wind, raw), ([], []))
        self.assertIn('no wind sensor', said[0])

    def test_unknown_calibration_stops_before_anything_turns_on(self):
        for name in ('zero_wind_v', 'board_5v_v'):
            changes = {'wind_sensor.kind': 'rev_p', 'wind_sensor.' + name: 'unknown: not measured'}
            with self.assertRaises(SettingUnknown):
                check_before_start(sim_settings(changes), self.plan([('T1', 'G-fast')], name),
                                   PretendFlight(PretendRig(sim_settings()).world), True)

    def test_flight_side_never_hears_about_the_wind(self):
        """It would give away when the gust comes."""
        for test in ('T1', 'T2', 'T4', 'T5'):
            _, _, flight = self.session([(test, 'G-fast')])
            self.assertEqual({what for _, what, _ in flight.told}, {'get_ready', 'gust_over'})

    def test_damaged_lines_are_skipped(self):
        rig, heard = PretendRig(sim_settings()).rig, []
        rig.on_wind = lambda *reading: heard.append(reading)
        rig.on_line = lambda board, line: self.fail('these would fill up events.csv')
        for line in ('WIND,', 'WIND,12', 'WIND,1,2,3,4', 'WIND,5,x,7', 'WIND,5,300,180'):
            rig.heard(ARDUINO, line)
        self.assertEqual([reading[:3] for reading in heard], [(5, 300, 180)])

    def test_makers_formula(self):
        """Worked out by hand: 25 C, 0.5 V above still air. (0.5 / (3.038517 x 25^0.115157)
        / 0.087288) ^ 3.009364 = 2.21 mph = 0.99 m/s."""
        sensor = RevP(sim_settings({'wind_sensor.board_5v_v': 5.0,
                                    'wind_sensor.zero_wind_v': 1.35}))
        count = lambda volts: volts / 5 * 1023
        self.assertAlmostEqual(sensor.speed(count(1.85), count(0.8875))[0], 0.99, delta=0.01)
        self.assertEqual(sensor.speed(count(1.35), count(0.8875)), (0.0, None))
        self.assertEqual(sensor.speed(count(1.30), count(0.8875)), (0.0, None))
        for out, temperature, problem in ((1.2, 0.8875, 'below still air'),
                                          (3.4, 0.8875, 'too high'), (1.85, 0.40, 'temperature'),
                                          (1.85, 1.40, 'temperature')):
            speed, why = sensor.speed(count(out), count(temperature))
            self.assertIsNone(speed)
            self.assertIn(problem, why)

    def test_calm_unchanging_wait_before_a_normal_gust_counts(self):
        (gusts, wind, raw), said, _ = self.session(sim__wind_sensor_noise_m_s=0)
        before = self.around(gusts[0], wind, -8, 0)
        self.assertGreater(len(before), 790)
        same = {r['out_count'] for r in raw[:len(before)]}
        self.assertEqual(len(same), 1)                  # it really never changed
        self.assertEqual({r['wind_m_s'] for r in wind if r in before}, {before[0]['wind_m_s']})
        self.assertNotIn('', {r['wind_m_s'] for r in wind})
        self.assertFalse([line for line in said if 'WARNING' in line])

    def test_no_gust_at_the_sensor_is_cant_tell(self):
        """Too high, or level with the rows that are off in the lopsided gust."""
        for gust, height, problem in (('G-fast', 1.9, "can't tell if stuck"),
                                      ('G-asym', 0.6, "can't tell if stuck"),
                                      ('G-fast', 0.6, 'stuck')):
            (_, wind, raw), said, _ = self.session(
                [('T1', gust)], sensor='stuck', wind_sensor__spot=[0.75, 0.2, height])
            self.assertEqual({r['problem'] for r in raw}, {problem})
            self.assertEqual({r['wind_m_s'] for r in wind}, {''})
            self.assertIn(problem, said[-1])

    def test_flaps_that_never_opened_are_no_test_for_the_sensor(self):
        settings = sim_settings({'wind_sensor.kind': 'rev_p', 'sim.flaps_stuck': True})
        pretend = PretendRig(settings)
        pretend.boards[ARDUINO].wind_sensor = 'stuck'
        log = RunLog(self.folder, '2027-01-02_SIM-flaps_run01', settings)
        self.addCleanup(log.close)
        runner = GustRunner(settings, pretend.rig, pretend.world, PretendFlight(pretend.world), log,
                            self.plan([('T1', 'G-fast')]), True, say=lambda line: None)
        runner.run(1)
        log.close()
        problems = {row['problem'] for row in read(log.folder, 'wind_raw')}
        self.assertEqual(problems, {"can't tell if stuck"})

    def test_where_a_gust_reaches(self):
        settings = load()
        everything = fan_speeds(settings, 'all_on', 60)
        lopsided = fan_speeds(settings.changed({'fans.stops_at_zero': True}), 'all_on', 60, [4, 5])
        for spot, speeds, reaches in (((0.0, 0.2, 0.9), everything, True),
                                      ((0.0, 0.2, 0.9), lopsided, True),
                                      ((0.0, 0.2, 0.6), everything, True),
                                      ((0.0, 0.2, 0.6), lopsided, False),
                                      ((0.0, 0.6, 0.9), everything, False),
                                      ((-0.8, 0.2, 0.9), everything, False)):
            self.assertEqual(gust_reaches(settings, speeds, spot), reaches, spot)

    def test_flat_stretch_at_the_end(self):
        settings = sim_settings({'wind_sensor.stuck_after_s': 0.05})     # 5 readings
        for counts, bad, since in (([1, 9, 4, 4, 5, 4, 5], (), 2),
                                   ([1, 9, 4, 4, 5, 4], (), None),       # too short
                                   ([4, 4, 4, 4, 4, 9], (), None),       # it changed again
                                   ([4, 5, 6, 7, 8, 9, 10], (), None),   # a slow change is one too
                                   ([1, 4, 4, 4, -1, 4, 4], (4,), 1)):   # a loose wire isn't
            problems = ['not connected' if i in bad else None for i in range(len(counts))]
            self.assertEqual(flat_since(settings, [(0, c, 0, 0) for c in counts], problems),
                             since, counts)

    def test_wire_that_comes_off_before_the_gust_leaves_no_proof(self):
        """Flat, then unplugged: nobody saw the gust move it."""
        settings = sim_settings({'wind_sensor.kind': 'rev_p'})
        log = mock.Mock()
        wind = WindLog(settings, mock.Mock(checks=[1], to_shared_us=lambda us: us), log)
        wind.start(1)
        for i in range(1000):
            wind.heard(i * 10_000, 275 if i < 600 else -1, 180, 0)
        self.assertEqual(wind.finish(6_000_000, True), "can't tell if stuck")

    def test_sensor_can_stand_somewhere_else(self):
        self.assertEqual(sensor_spot(load().changed({'wind_sensor.spot': [2.25, 0.1, 1.2]})),
                         (1.5, 0.1, 1.2))


class WindMapTest(FolderTest):
    """Records wind with the flaps held open. Nobody is near while the fans run."""
    PLACES = [(0.75, 0.0, 0.9), (2.25, 0.2, 1.2)]

    def settings(self, **changes):
        return sim_settings({'wind_sensor.kind': 'rev_p', 'wind_map.record_s': 5} | {
            k.replace('__', '.'): v for k, v in changes.items()})

    def do(self, places=None, ask=None, first=1, prepare=None, **changes):
        """Returns (reason, missing, next point), and keeps pretend, asked and the log."""
        settings, self.asked = self.settings(**changes), []
        self.pretend = pretend = PretendRig(settings)
        if prepare:
            prepare(pretend)

        def person(question, place):
            self.asked.append((question, place, pretend.wall.running(), pretend.flaps_open()))
            if place:
                pretend.boards[ARDUINO].sensor_at = place
            answer = ask(len(self.asked)) if ask else None
            return answer if answer is not None else 'go' if 'Type go' in question else 'off'

        log = RunLog(self.folder, next_run_name(self.folder, 'SIM-Phase0-map'), settings)
        self.addCleanup(log.close)
        self.said = []
        answer = WindMap(settings, pretend.rig, pretend.world, log, person, True,
                         self.said.append).run(places or self.PLACES, first)
        log.close()
        self.wind, self.raw, self.events = (read(log.folder, n)
                                            for n in ('wind', 'wind_raw', 'events'))
        pretend.world.run_for(200_000)
        self.assertEqual((pretend.wall.running(), pretend.flaps_open()), (0, 0))
        return answer

    def test_points_match_the_phase_0_page(self):
        settings = load()
        grid, low = points(settings, 'grid'), points(settings, 'low')
        self.assertEqual((len(grid), len(set(grid)), len(low)), (55, 55, 18))
        self.assertEqual((grid[0], grid[-1]), ((0.75, -0.4, 1.2), (2.75, 0.4, 1.2)))
        self.assertEqual((low[0], low[-1]), ((0.75, -0.4, 0.9), (2.75, 0.4, 0.9)))
        self.assertEqual(points(settings, 'check'), [(0.75, 0.0, 0.9), (2.25, 0.0, 1.2)])
        self.assertEqual([p[2] for p in points(settings, 'heights')],
                         [0.8, 0.9, 1.0, 1.1, 1.2, 1.3])
        with self.assertRaises(SettingWrong):
            points(settings, 'everywhere')

    def test_a_whole_run(self):
        # Without the pretend roughness, a weak reading can only mean a build-up.
        smooth = {'sim__swirl_middle_share': 0.0, 'sim__swirl_edge_share': 0.0}
        self.assertEqual(self.do(**smooth), ('finished', [], None))
        self.assertEqual({row['gust_number'] for row in self.wind}, {''})
        for x, y, z in (('0.0', '0.0', '0.9'), ('1.5', '0.2', '1.2')):
            speeds = [float(r['wind_m_s']) for r in self.wind
                      if (r['x_m'], r['y_m'], r['z_m']) == (x, y, z)]
            self.assertAlmostEqual(len(speeds), 500, delta=3)
            self.assertGreater(min(speeds), 1.0)          # only steady wind, no build-up
        self.assertEqual(len(self.wind), len(self.raw))
        self.assertEqual([e['detail'].split(': ')[1] for e in self.events
                          if e['event'] == 'wind_point'], ['good', 'good'])

    def test_waits_for_the_air_before_recording(self):
        first = []
        for seconds in (0, 5):
            self.do(wind_map__air_settle_s=seconds)
            first.append(int(self.wind[0]['arrival_time_shared_us']))
        self.assertAlmostEqual(first[1] - first[0], 5e6, delta=1e5)

    def test_fans_and_flaps_are_off_whenever_the_program_talks_to_a_person(self):
        self.do()
        self.assertEqual(['off' if 'type off' in q else 'go' for q, *_ in self.asked],
                         ['off', 'go'] * 2)
        for question, _, running, _ in self.asked:
            self.assertEqual(running, 0, question)
        self.assertEqual([flaps for *_, flaps in self.asked], [0] * 4)

    def test_only_the_exact_word_goes_on(self):
        for answers in ({1: ''}, {1: 'go'}, {2: ''}, {2: 'yes'}, {2: 'q'}):
            reason, missing, following = self.do(ask=answers.get)
            self.assertIn('nobody typed', reason)
            self.assertEqual((missing, following, self.wind), ([], 1, []))

    def stop_while_recording(self, action):
        def prepare(pretend):
            def look():
                if any('Recording' in line for line in self.said):
                    pretend.world.after(2e6, lambda: action(pretend))
                else:
                    pretend.world.after(1e5, look)
            pretend.world.after(1e5, look)
        self.said = []
        answer = self.do(prepare=prepare)
        self.assertGreater(len(self.raw), 100)
        self.assertEqual({row['wind_m_s'] for row in self.wind}, {''})    # kept, never counted
        self.assertEqual({row['problem'] for row in self.raw}, {'stopped early'})
        return answer

    def test_enter_stops_everything(self):
        self.assertEqual(self.stop_while_recording(lambda p: p.rig.person_stops()),
                         ('someone pressed ENTER', [], 1))

    def test_ctrl_c_stops_everything(self):
        def press(_):
            raise KeyboardInterrupt
        self.assertEqual(self.stop_while_recording(press), ('someone pressed Ctrl-C', [], 1))

    def test_unplugged_pico_stops_everything_and_is_reported(self):
        reason, missing, _ = self.stop_while_recording(lambda p: p.unplugged.add('pico 2'))
        self.assertIn('pico 2 stopped answering', reason)
        self.assertEqual(missing, ['pico 2'])

    def test_a_mistake_in_our_code_still_stops_everything(self):
        def break_it(_):
            raise ZeroDivisionError
        with self.assertRaises(ZeroDivisionError):
            self.stop_while_recording(break_it)
        self.pretend.world.run_for(200_000)
        self.assertEqual((self.pretend.wall.running(), self.pretend.flaps_open()), (0, 0))

    def test_stuck_flaps_stop_everything(self):
        self.assertIn('SWITCH_TIMEOUT', self.do(sim__flaps_stuck=True)[0])

    def test_dead_sensor_is_never_calm_and_ends_after_two_tries(self):
        for state in ('unplugged', 'unpowered', 'stuck'):
            reason, _, following = self.do(
                prepare=lambda p: setattr(p.boards[ARDUINO], 'wind_sensor', state))
            self.assertIn('gave nothing 2 times at point 1', reason)
            self.assertEqual(following, 1)
            self.assertEqual({row['wind_m_s'] for row in self.wind}, {''})

    def test_a_calm_moment_with_the_fans_on_is_not_stuck(self):
        """The last 4 of 5 seconds never change, but the first one did."""
        def prepare(pretend):
            board = pretend.boards[ARDUINO]
            real = board._wind_counts

            told = {}

            def counts():
                """Calm from 1 s after each "Recording" on the screen."""
                started = told.setdefault(len(self.said), pretend.world.now_us)
                return (300, 180) if self.said and pretend.world.now_us > started + 1e6 else real()
            board._wind_counts = counts
        self.assertEqual(self.do(prepare=prepare)[0], 'finished')
        self.assertNotIn('', {row['wind_m_s'] for row in self.wind})
        self.assertGreater(sum(row['out_count'] == '300' for row in self.raw), 300)

    def test_goes_on_where_it_stopped(self):
        self.assertEqual(self.do(ask={3: ''}.get)[2], 2)
        self.assertEqual(self.do(first=2), ('finished', [], None))
        self.assertEqual({row['x_m'] for row in self.wind}, {'1.5'})

    def test_pattern_and_speed_are_in_the_log(self):
        main_folder = os.path.join(self.folder, 'out')
        with contextlib.redirect_stdout(io.StringIO()) as said:
            wind_map_main(['--pattern', 'top_rows', '--percent', '45', '--out', main_folder])
        self.assertIn('SIMULATED', said.getvalue())
        run, = os.listdir(main_folder)
        self.assertRegex(run, r'_SIM-Phase0-map_run01$')
        with open(os.path.join(main_folder, run, 'settings_used.json')) as f:
            used = json.load(f)['run']
        self.assertEqual((used['fan_pattern'], used['fan_percent']), ('top_rows', 45))

    def test_real_boards_need_every_permission(self):
        """Each one is a person's yes. Missing any one of them, nothing opens."""
        ready = self.settings(fans__full_wall_allowed=True, run__purpose='calibration',
                              flight__phase_0_page_approved=True)
        check_wind_map(ready, False)
        for name, value, words in (('fans.full_wall_allowed', False, 'SAFETY HOLD'),
                                   ('flight.phase_0_page_approved', False, 'not approved'),
                                   ('run.purpose', 'practice', 'calibration run'),
                                   ('run.purpose', 'main', 'calibration run'),
                                   ('wind_sensor.kind', 'none', 'no wind sensor')):
            with self.assertRaisesRegex(SettingWrong, words):
                check_wind_map(ready.changed({name: value}), False)
        for name in ('wind_map.air_settle_s', 'run.fan_percent', 'wind_sensor.zero_wind_v'):
            with self.assertRaises(SettingUnknown):
                check_wind_map(ready.changed({name: 'unknown'}), False)

    def test_real_fans_stay_refused_with_every_number_filled_in(self):
        """settings.toml as it is today, with the still unknown numbers measured. Only the two
        holds are left, and each one alone is enough."""
        settings = load().changed({
            'wind_sensor.kind': 'rev_p', 'wind_sensor.board_5v_v': 5.0,
            'wind_sensor.zero_wind_v': 1.35, 'fans.settle_s': 4, 'fans.stops_at_zero': True,
            'run.fan_percent': 60, 'run.purpose': 'calibration'})
        with self.assertRaisesRegex(SettingWrong, 'SAFETY HOLD'):
            check_wind_map(settings, False)
        with self.assertRaisesRegex(SettingWrong, 'not approved'):
            check_wind_map(settings.changed({'fans.full_wall_allowed': True}), False)
        with self.assertRaisesRegex(SettingWrong, 'SAFETY HOLD'):
            check_wind_map(settings.changed({'flight.phase_0_page_approved': True}), False)
        check_wind_map(settings.changed({'fans.full_wall_allowed': True,
                                         'flight.phase_0_page_approved': True}), False)

    def test_speed_names(self):
        for name, percent in (('low', 40), ('medium', 60), ('high', 80)):
            with contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch('rig.wind_map.pretend_map', return_value=('', [], None, 0, '')) as run:
                wind_map_main(['--speed', name])
            self.assertEqual(run.call_args[0][0].get('run.fan_percent'), percent)

    def real(self, answers):
        """The --real path with the ports and the clock replaced. answers: what is typed at each
        prompt. Returns what the screen said, and leaves the log in self.folder."""
        settings = self.settings(fans__full_wall_allowed=True, run__purpose='calibration',
                                 flight__phase_0_page_approved=True)
        pretend, answers = PretendRig(settings), iter(answers)
        world = pretend.world
        world.ports, world.on_typed = [], None

        def look():
            """Types the next answer 1 s after a question, or ENTER during a recording."""
            if world.on_typed and world.on_typed != pretend.rig.person_stops:
                world.on_typed(next(answers))
            world.after(1e6, look)
        world.after(1e6, look)
        said = io.StringIO()
        with contextlib.redirect_stdout(said), mock.patch('rig.real_ports.connect'), \
                mock.patch('rig.real_ports.RealTime', return_value=world), \
                mock.patch('rig.wind_map.Rig', return_value=pretend.rig), \
                mock.patch('rig.run.person_says', return_value=True):
            real_wind_map(settings, self.PLACES, self.folder, 1)
        world.run_for(200_000)
        self.assertEqual((pretend.wall.running(), pretend.flaps_open()), (0, 0))
        return said.getvalue()

    def test_the_real_path_with_pretend_boards(self):
        said = self.real(['off', 'GO ', 'off', 'go'])
        self.assertIn('Run over: finished', said)
        self.assertIn('Turn the FAN POWER OFF now', said)
        run, = os.listdir(self.folder)
        self.assertRegex(run, r'\d_Phase0-map_run01$')

    def test_enter_at_a_real_prompt_stops_everything(self):
        said = self.real(['off', 'go', ''])
        self.assertIn('nobody typed off', said)
        self.assertIn('--from 2', said)

    def test_real_command_refuses_today(self):
        with mock.patch('rig.real_ports.connect', side_effect=AssertionError('opened a port')):
            with self.assertRaisesRegex(SystemExit, 'SAFETY HOLD'):
                wind_map_main(['--real', '--speed', 'medium'])


class BenchTest(unittest.TestCase):

    def console(self, **changes):
        pretend = PretendRig(sim_settings(changes), strict=False)
        said = []
        return pretend, Console(pretend.rig, said.append), said

    def type(self, pretend, console, said, text, wait_s=0.7):
        said.clear()
        console.typed(text)
        pretend.world.run_for(wait_s * 1e6)
        return '\n'.join(said)

    def test_console_shows_the_wind_sensor(self):
        pretend, console, said = self.console(**{'wind_sensor.kind': 'rev_p'})
        self.assertRegex(self.type(pretend, console, said, 'w', 1.2),
                         r'OUT 1\.\d{3} V, TMP 0\.88\d V, about 0\.0\d m/s')
        pretend.boards[ARDUINO].wind_sensor = 'unplugged'
        said.clear()
        pretend.world.run_for(2_000_000)
        self.assertIn('NOT CONNECTED', said[-1])
        self.type(pretend, console, said, 'w')
        self.assertNotIn('Wind sensor', self.type(pretend, console, said, '', 2))

    def test_console_shows_raw_numbers_before_anything_is_measured(self):
        pretend, console, said = self.console()
        console.settings = console.settings.changed({'wind_sensor.board_5v_v': 'unknown: x'})
        pretend.boards[ARDUINO]._wind_counts = lambda: (276, 181)
        self.assertIn('OUT 276.0, TMP 181.0 of 1023', self.type(pretend, console, said, 'w', 1.2))

    def test_fan_keeps_going_while_the_console_is_open(self):
        pretend, console, said = self.console()
        self.type(pretend, console, said, 'f R2C4 30', 5)
        self.assertEqual(pretend.wall.running(), 1)
        self.type(pretend, console, said, '')             # just ENTER
        self.assertEqual(pretend.wall.running(), 0)
        self.type(pretend, console, said, 'f R2C5 30')    # and it can go on after a stop
        self.assertEqual(pretend.wall.running(), 1)

    def test_safety_hold_allows_one_fan(self):
        pretend, console, said = self.console()
        self.type(pretend, console, said, 'f R1C1 30')
        self.assertIn('HOLD', self.type(pretend, console, said, 'f R1C2 30'))
        self.assertIn('HOLD', self.type(pretend, console, said, 'f 30'))
        self.assertEqual(pretend.wall.running(), 1)
        self.type(pretend, console, said, 'f R1C1 0')
        self.type(pretend, console, said, 'f R1C2 30')
        self.assertEqual(pretend.wall.running(), 1)

    def test_gust_shows_the_opening_time(self):
        pretend, console, said = self.console()
        self.assertIn('took 80', self.type(pretend, console, said, 'g 300'))
        pretend, console, said = self.console(**{'sim.flaps_stuck': True})
        self.assertIn('never closed', self.type(pretend, console, said, 'g 300'))

    def test_wrong_words_do_nothing(self):
        pretend, console, said = self.console()
        for text in ('f', 'f R9C1 30', 'f R1C1', 'f R1C1 101', 'f R1C1 -5', 'hello'):
            self.type(pretend, console, said, text)
            self.assertTrue(said, text)
        self.assertEqual(pretend.wall.running(), 0)

    def test_one_fan_check(self):
        for typed, answer in (('yes', True), ('no', False), ('maybe', None)):
            pretend = PretendRig(sim_settings())
            most = []
            pretend.world.every(100_000, lambda: most.append(pretend.wall.running()))
            said = []
            self.assertEqual(one_fan(pretend.rig, sim_settings(), 'R3C4', lambda _: typed,
                                     said.append), answer)
            self.assertEqual((max(most), pretend.wall.running()), (1, 0))


class ArduinoProgramTest(unittest.TestCase):
    """The real rig_controller.ino, compiled for this computer."""

    @classmethod
    def setUpClass(cls):
        compiler = shutil.which('g++')
        if not compiler:
            raise unittest.SkipTest('needs the g++ compiler')
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.program = os.path.join(folder.name, 'rig')
        here = os.path.join(REPO, 'tests', 'arduino_on_pc')
        subprocess.run([compiler, '-std=c++17', '-I' + here,
                        '-I' + os.path.join(REPO, 'firmware', 'rig_controller'),
                        os.path.join(here, 'run_rig.cpp'), '-o', cls.program], check=True)

    def do(self, *steps):
        done = subprocess.run([self.program], input='\n'.join(steps) + '\n', text=True,
                              capture_output=True, timeout=30, check=True)
        return done.stdout.splitlines()[1:]              # without the greeting

    def assertSafe(self, state):
        closed = load().get('arduino.servo_closed_deg')
        self.assertRegex(state, r'^STATE %d 0 ' % closed)

    def test_reports_the_switch_during_the_gust(self):
        said = self.do('> g 800', '+ 100', '?', '> k', '+ 400', '> k', '+ 400')
        self.assertEqual(said[0], 'OK,GUST,1,800')
        self.assertRegex(said[1], r'^EVT,SWITCH,\d+$')
        self.assertRegex(said[2], '^STATE')              # so it came before the end
        self.assertEqual(said[1].split(',')[2], said[3].split(',')[4])

    def test_answers_with_its_time(self):
        said = self.do('> t', '+ 500', '> t', '+ 600', '> t', '> t 5')
        times = [int(line.split(',')[2]) for line in said[:3]]
        self.assertAlmostEqual(times[1] - times[0], 500_000, delta=1000)
        self.assertLess(times[2], times[1])              # its clock went back to zero
        self.assertEqual(said[3], 'ERR,UNEXPECTED_VALUE')

    def test_stops_itself_after_one_quiet_second(self):
        said = self.do('> f 40', '> o', '+ 990', '?', '+ 30', '?')
        self.assertRegex(said[-3], r'^STATE 75 128 ')
        self.assertEqual(said[-2], 'FAULT,QUIET')
        self.assertSafe(said[-1])

    def test_quiet_stop_also_ends_a_long_gust(self):
        said = self.do('> g 2000', '+ 1100', '?')
        self.assertEqual(said[2], 'FAULT,QUIET')
        self.assertRegex(said[3], r'^GUST,1,2000,\d+,\d+,\d+$')
        self.assertSafe(said[4])

    def test_keep_going_message_works_across_the_clock_reset(self):
        steps = ['> f 40'] + ['+ 400', '> k'] * 8 + ['?']
        said = self.do(*steps)
        self.assertEqual(said[0], 'OK,FAN,40')
        self.assertEqual(len(said), 2)                   # k gets no answer, and no fault
        self.assertIn(' 128 ', said[1])

    def test_says_nothing_when_all_is_off(self):
        self.assertEqual(self.do('+ 5000'), [])

    def test_stop_closes_the_flaps_and_stops_the_fans(self):
        for steps in (['> f 100', '> g 800', '+ 200'], ['> f 100', '> o', '+ 200']):
            said = self.do(*steps, '> x', '?')
            self.assertIn('OK,STOP', said)
            self.assertSafe(said[-1])

    def test_stuck_flaps(self):
        said = self.do('open -1', '> f 50', '> g 800', '+ 600', '?')
        self.assertIn('FAULT,SWITCH_TIMEOUT', said)
        self.assertRegex(said[-2], r'^GUST,1,800,\d+,-1,\d+$')
        self.assertSafe(said[-1])
        self.assertRegex(self.do('open -1', '> g 120', '+ 300')[-1], r',-1,\d+$')

    def wind_lines(self, said):
        return [[int(value) for value in line.split(',')[1:]] for line in said
                if line.startswith('WIND')]

    def test_wind_readings_come_100_times_a_second(self):
        said = self.do('wind 300 181', '+ 500', '> w 1', '+ 500', '> w 0', '+ 500')
        self.assertEqual((said[0], said[-1]), ('OK,WIND,1', 'OK,WIND,0'))
        wind = self.wind_lines(said)
        self.assertAlmostEqual(len(wind), 50, delta=1)
        self.assertEqual({tuple(row[1:]) for row in wind}, {(300, 181)})
        self.assertEqual({(b[0] - a[0]) % 2 ** 32 for a, b in zip(wind, wind[1:])}, {10_000})

    def test_loose_wire_is_not_a_number(self):
        """The pretend loose wire shows 280, which would look like calm air."""
        for pins, wanted in (('-1 181', (-1, 181)), ('300 -1', (300, -1)), ('-1 -1', (-1, -1))):
            wind = self.wind_lines(self.do('wind ' + pins, '> w 1', '+ 100'))
            self.assertEqual({tuple(row[1:]) for row in wind}, {wanted})

    def test_wind_never_stands_in_front_of_the_flap_switch(self):
        said = self.do('wind 300 181', '> w 1', '+ 200', '> g 300', '+ 400')
        start = said.index('OK,GUST,1,300')
        self.assertTrue(said[start + 1].startswith('EVT,SWITCH,'))
        times = [row[0] for row in self.wind_lines(said)]    # and none of them got lost
        self.assertEqual({(b - a) % 2 ** 32 for a, b in zip(times, times[1:])}, {10_000})

    def test_wind_waits_for_room_and_drops_the_oldest(self):
        said = self.do('wind 300 181', '> w 1', 'room 39', '+ 900', '?', 'room 63', '+ 20')
        self.assertRegex(said[1], '^STATE')                  # nothing was sent without room
        now = int(said[1].split()[3])
        wind = self.wind_lines(said)
        self.assertAlmostEqual(len(wind), 65, delta=2)
        self.assertAlmostEqual((now - wind[0][0]) % 2 ** 32, 640_000, delta=15_000)

    def test_numbers_match_the_settings(self):
        with open(os.path.join(REPO, 'firmware/rig_controller/rig_controller.ino')) as f:
            program = f.read()
        for name, setting in (('QUIET_STOP_MS', 'stop_if_quiet_ms'),
                              ('SWITCH_TIMEOUT_MS', 'switch_timeout_ms'),
                              ('SERVO_CLOSED_DEG', 'servo_closed_deg'),
                              ('SERVO_OPEN_DEG', 'servo_open_deg'),
                              ('GUST_MIN_MS', 'gust_min_ms'), ('GUST_MAX_MS', 'gust_max_ms'),
                              ('SERIAL_BAUD', 'baud'), ('PIN_FAN_PWM', 'pin_fan'),
                              ('PIN_SERVO', 'pin_servo'), ('PIN_SWITCH', 'pin_flap_switch')):
            value = re.search(r'\b%s\s*=\s*(\d+)' % name, program)[1]
            self.assertEqual(int(value), load().get('arduino.' + setting), name)
        for name, setting in (('PIN_WIND_OUT', 'pin_out'), ('PIN_WIND_TMP', 'pin_temperature')):
            value = re.search(r'%s\s*=\s*(\w+)' % name, program)[1]
            self.assertEqual(value, load().get('wind_sensor.' + setting))
        every_us = int(re.search(r'WIND_EVERY_US\s*=\s*(\d+)', program)[1])
        self.assertEqual(1e6 / every_us, load().get('wind_sensor.readings_per_s'))


class PicoProgramTest(unittest.TestCase):
    """The real fan_pico/main.py with pretend pins."""

    def setUp(self):
        path = os.path.join(REPO, 'firmware', 'fan_pico', 'main.py')
        spec = importlib.util.spec_from_file_location('fan_pico', path)
        self.pico = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.pico)
        self.pico.time = types.SimpleNamespace(ticks_diff=lambda a, b: a - b)
        self.pins, self.said = {}, []

    def board(self, number):
        return self.pico.FanBoard(number, self.pins.__setitem__, self.said.append)

    def test_settings_match(self):
        settings = load()
        self.assertEqual([list(c) for c in self.pico.COLUMNS.values()],
                         settings.get('picos.columns'))
        self.assertEqual(self.pico.ROWS, settings.get('fans.rows'))
        self.assertEqual(self.pico.FIRST_PIN, settings.get('picos.first_pin'))
        self.assertEqual(self.pico.STOP_IF_QUIET_MS, settings.get('picos.stop_if_quiet_ms'))
        self.assertEqual({n: self.pico.fans_of(n) for n in self.pico.COLUMNS},
                         fans_by_pico(settings))

    def test_no_two_fans_share_a_speed_signal(self):
        """Pins 16 apart share one, so 16 pins in a row are all different."""
        signals = [pin % 16 for pin in self.pico.pins_used()]
        self.assertEqual(len(signals), len(set(signals)))
        self.assertGreaterEqual(len(signals), max(len(self.pico.fans_of(n)) for n in (1, 2, 3)))

    def test_each_fan_on_its_own(self):
        board = self.board(2)
        board.line('f R1C3 100', 0)
        board.line('f r2c3 40', 0)
        self.assertEqual(self.pins, {0: 65535, 1: 26214})
        self.assertEqual(self.said, ['OK,FAN,R1C3,100', 'OK,FAN,R2C3,40'])
        board.line('s', 0)
        self.assertEqual(self.said[-1], 'STATUS,2,2')
        self.assertEqual(which_board(self.said[-1]), 'pico 2')

    def test_stop_and_quiet_stop(self):
        board = self.board(1)
        board.line('f R1C1 40', 0)
        board.line('x right now!', 10)
        self.assertEqual((set(self.pins.values()), self.said[-1]), ({0}, 'OK,STOP'))
        board.line('f R1C1 40', 100)
        board.line('k', 900)
        board.check(1900)
        self.assertEqual(self.pins[0], 26214)
        board.check(1901)
        self.assertEqual((set(self.pins.values()), self.said[-1]), ({0}, 'FAULT,QUIET'))
        board.check(9000)
        self.assertEqual(self.said.count('FAULT,QUIET'), 1)

    def test_refuses_what_it_does_not_understand(self):
        board = self.board(1)
        for line in ('f R1C3 40', 'f R1C1 101', 'f R1C1 -1', 'f R1C1 x', 'f R1C1', 'q', 's 1'):
            board.line(line, 0)
            self.assertTrue(self.said[-1].startswith('ERR,'), line)
        self.assertFalse(board.any_on())
        nobody = self.board(0)
        nobody.line('f R1C1 40', 0)
        self.assertEqual(self.said[-1], 'ERR,NO_BOARD_NUMBER')

    def test_inverted_shifters(self):
        self.pico.INVERTED = True
        self.assertEqual([self.pico.duty(p) for p in (0, 100)], [65535, 0])

    def test_all_pins_start_at_zero_and_end_at_zero(self):
        """The main loop itself: one fan on, then silence, then someone stops the program."""
        duties = {}

        class PWM:
            def __init__(self, pin, freq, duty_u16):
                self.pin = pin
                duties[pin] = [duty_u16]
                assert freq == 25000

            def duty_u16(self, value):
                duties[self.pin].append(value)

        watchdogs = []
        machine = types.SimpleNamespace(
            Pin=lambda n: n, PWM=PWM,
            WDT=lambda timeout: watchdogs.append(timeout) or mock.Mock())
        letters = iter('f R1C1 50\n')
        clock = [0]

        def sleep(_):
            clock[0] += 10
            if clock[0] > 1500:
                raise KeyboardInterrupt
        ready = iter([True] * 10 + [False] * 200)
        self.pico.time = types.SimpleNamespace(ticks_ms=lambda: clock[0], ticks_diff=lambda a, b: a - b,
                                               sleep_ms=sleep)
        self.pico.select = mock.Mock(POLLIN=1)
        self.pico.select.poll.return_value.poll = lambda _: next(ready)
        self.pico.sys = types.SimpleNamespace(
            stdin=types.SimpleNamespace(read=lambda _: next(letters)))
        self.pico.read_board_number = lambda: 1
        with mock.patch.dict(sys.modules, machine=machine), \
                contextlib.redirect_stdout(io.StringIO()) as screen, \
                self.assertRaises(KeyboardInterrupt):
            self.pico.main()
        self.assertEqual(sorted(duties), list(range(15)))
        self.assertEqual({values[0] for values in duties.values()}, {0})
        self.assertIn(32767, duties[0])
        self.assertEqual({values[-1] for values in duties.values()}, {0})
        self.assertIn('FAULT,QUIET', screen.getvalue())
        self.assertEqual(watchdogs, [2000])              # only started with the first fan

    def test_pretend_pico_says_what_the_real_one_says(self):
        with open(os.path.join(REPO, 'sim', 'pretend_boards.py')) as f:
            pretend = f.read().split('class PretendPico')[1]
        with open(os.path.join(REPO, 'firmware', 'fan_pico', 'main.py')) as f:
            real = f.read()
        for reply in re.findall(r"'((?:OK|ERR|FAULT|STATUS),?[A-Z_]*)", pretend):
            self.assertIn(reply, real)


class SafetyTest(unittest.TestCase):

    def test_only_one_file_can_reach_hardware(self):
        found = []
        for file in glob.glob(os.path.join(REPO, 'rig', '*.py')):
            with open(file) as f:
                if re.search(r'(?m)^\s*(import|from)\s+(cflib|serial|usb|socket)', f.read()):
                    found.append(os.path.basename(file))
        self.assertEqual(found, ['real_ports.py'])


if __name__ == '__main__':
    unittest.main()
