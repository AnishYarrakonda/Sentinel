"""Tests the analysis with pretend data that has a known answer. No hardware is touched."""

import csv
import dataclasses
import glob
import hashlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest import mock

import numpy as np

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO)

from analysis import controller_recordings as recordings  # noqa: E402
from analysis import phase0  # noqa: E402
from analysis.discard import BlindGust, blind, judge  # noqa: E402
from analysis.logs import (Condition, changed_settings, changed_since, check_run,  # noqa: E402
                           condition_of, load_run, one_condition_flights,
                           wanted_conditions)
from analysis.measures import measure  # noqa: E402
from analysis.pretend_data import (FAULTS, PretendRun, pretend_gusts,  # noqa: E402
                                   true_average, write_main_logs, write_phase0_logs)
from analysis.results import Analysis, holm, october_crossing, second_looks  # noqa: E402
from analysis.run_all import (Stop, count_table, decide, main,  # noqa: E402
                              measured, ready_for_results, tilt_by_test)
from shared.settings import SettingUnknown, load  # noqa: E402
from sim.run_gust import run_gust, sim_settings  # noqa: E402

QUICK = {'analysis.resamples': 1000}
MEDIUM = Condition('pid', 'none', 0, 'G-slow', 'main')
SCOUT = Condition('learning', 'scout', 300, 'G-slow', 'main')


def fingerprint(folder):
    result = {}
    for file in sorted(glob.glob(os.path.join(folder, '**', '*.*'), recursive=True)):
        with open(file, 'rb') as f:
            result[file] = hashlib.sha256(f.read()).hexdigest()
    return result


def change_box(folder, file, row, column, value):
    """Break one value in a pretend log on purpose."""
    path = os.path.join(folder, file + '.csv')
    with open(path, newline='') as f:
        rows = list(csv.reader(f))
    rows[row + 1][rows[0].index(column)] = value
    with open(path, 'w', newline='') as f:
        csv.writer(f).writerows(rows)


class FolderTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.settings = sim_settings(QUICK)

    def one_run(self, *gusts, name='2027-01-01_SIM-x_run01', break_it=None):
        """A run with some gusts: (condition, average, fault)."""
        run = PretendRun(self.folder, name, self.settings, 1)
        run.check_clocks()
        for condition, average, fault in gusts:
            run.gust(condition, average, fault=fault)
        run.finish()
        if break_it:
            break_it(run.log.folder)
        return load_run(run.log.folder)

    def judged(self, run):
        return [judge(blind(run, g, self.settings), self.settings) for g in run.gusts]

    def problems(self, run):
        check_run(run, self.settings)
        return ' / '.join(p.what for p in run.problems)


def flight_of(offsets, seconds=5.0, hz=100, speed=0.3):
    """A drone told to fly along +x, sitting at an offset (x, y, z in m) from its command."""
    t = np.arange(-1, seconds, 1 / hz)
    drone = {'t': t, 'command_x_m': speed * t, 'command_y_m': 0 * t, 'command_z_m': 0 * t + 1.2,
             'command_roll_deg': 0 * t, 'command_pitch_deg': 0 * t + 3}
    for axis, off in zip('xyz', offsets):
        value = off(t) if callable(off) else off
        drone[axis + '_m'] = drone['command_%s_m' % axis] + value
    return drone


class MeasuresTest(unittest.TestCase):

    def setUp(self):
        self.settings = load()

    def test_an_error_along_the_path_is_not_hidden(self):
        found = measure(flight_of((0.05, 0, 0)), self.settings)
        self.assertAlmostEqual(found['average_cm'], 5)
        self.assertAlmostEqual(found['along_cm'], 5)
        self.assertAlmostEqual(found['across_cm'], 0)

    def test_along_across_and_height_are_kept_apart(self):
        found = measure(flight_of((0.03, 0.04, 0.12)), self.settings)
        for name, value in (('along_cm', 3), ('across_cm', 4), ('height_cm', 12),
                            ('average_cm', 5), ('average_3d_cm', 13), ('peak_cm', 5)):
            self.assertAlmostEqual(found[name], value, msg=name)
        in_3d = measure(flight_of((0.03, 0.04, 0.12)),
                        self.settings.changed({'analysis.deviation': '3d'}))
        self.assertAlmostEqual(in_3d['average_cm'], 13)

    def test_the_push_is_only_the_error_along_the_wind(self):
        drone = flight_of((lambda t: np.where(t < 2, -0.03, 0.03), 0.04, 0.12))
        found = measure(drone, self.settings)
        self.assertEqual(found['average_cm'], found['spot_cm'])      # Addendum 1 stays the main one
        self.assertAlmostEqual(found['spot_cm'], 5, delta=0.01)
        self.assertAlmostEqual(found['push_cm'], 3, delta=0.02)      # upwind counts as much as downwind
        push = measure(drone, self.settings.changed({'analysis.deviation': 'push'}))
        self.assertEqual((push['average_cm'], push['spot_cm']), (found['push_cm'], found['spot_cm']))
        self.assertAlmostEqual(push['peak_cm'], 3)

    def test_only_the_four_seconds_after_the_flaps_count(self):
        late = flight_of((lambda t: np.where((t < -0.02) | (t > 4.02), 1.0, 0.02), 0, 0))
        self.assertAlmostEqual(measure(late, self.settings)['average_cm'], 2, delta=0.01)

    def test_uneven_readings_do_not_pull_the_average(self):
        drone = flight_of((lambda t: np.where(t < 2, 0.10, 0.0), 0, 0))
        keep = (drone['t'] < 2) | (np.arange(len(drone['t'])) % 4 == 0)
        thin = {k: v[keep] for k, v in drone.items()}
        self.assertAlmostEqual(measure(thin, self.settings)['average_cm'], 5, delta=0.15)

    def test_recovery(self):
        back = flight_of((lambda t: np.where((t > 0.5) & (t < 1.5), 0.1, 0.0), 0, 0))
        found = measure(back, self.settings)
        self.assertEqual(found['recovered'], 1)
        self.assertAlmostEqual(found['recovery_s'], 1.5, delta=0.02)
        never = measure(flight_of((0.05, 0, 0)), self.settings)
        self.assertEqual((never['recovered'], never['recovery_s']), (0, 4.0))


class DiscardTest(FolderTest):

    def test_each_planted_fault_is_found_with_its_own_reason_only(self):
        run = self.one_run(*[(MEDIUM, 5, fault) for fault in FAULTS + [None]])
        for fault, decision in zip(FAULTS + [None], self.judged(run)):
            with self.subTest(fault):
                self.assertNotEqual(decision.state, 'undecided', decision.unclear)
                expected = {fault} if fault else set()
                self.assertEqual(set(decision.reasons), expected)

    def test_the_rules_are_never_told_the_condition(self):
        names = {f.name for f in dataclasses.fields(BlindGust)}
        self.assertFalse(names & {'test', 'controller', 'warning', 'warning_route', 'gust_type',
                                  'added_delay_ms', 'gust_open_ms', 'run_name', 'block_number'})
        for hidden in ('learning', 'reference', 'G-slow', 'T5'):
            run = self.one_run((SCOUT, 5, None), name='2027-01-01_SIM-%s_run01' % hidden)
            told = blind(run, run.gusts[0], self.settings)
            self.assertNotIn(hidden, repr(dataclasses.asdict(told)))

    def test_changing_the_labels_changes_no_decision(self):
        """Give every gust another condition's labels. The same gusts must go."""
        run = self.one_run(*[(MEDIUM, 5, fault) for fault in FAULTS + [None]])
        before = [(d.state, d.reasons) for d in self.judged(run)]
        for gust in run.gusts:
            gust |= {'test': 'T5', 'controller': 'learning', 'warning': 'scout',
                     'added_delay_ms': '300', 'gust_type': 'G-fast', 'gust_open_ms': '120'}
        self.assertEqual([(d.state, d.reasons) for d in self.judged(run)], before)

    def test_wrong_condition_is_caught(self):
        for column, value in (('controller', 'learning'), ('gust_open_ms', '120'), ('test', 'T9'),
                              ('warning_arrived_shared_us', '5')):
            run = self.one_run((MEDIUM, 5, None))
            run.gusts[0][column] = value
            self.assertEqual(self.judged(run)[0].reasons, ['shuffle_failed'], column)
            shutil.rmtree(run.folder)

    def test_missing_evidence_is_undecided_not_valid(self):
        for column, what in (('wind', 'wind'), ('scout_battery_v', 'battery')):
            run = self.one_run((MEDIUM, 5, None))
            if column == 'wind':
                run.wind = {}
            else:
                run.gusts[0][column] = ''
            decision = self.judged(run)[0]
            self.assertEqual(decision.state, 'undecided')
            self.assertIn(what, decision.unclear[0])
            shutil.rmtree(run.folder)

    def test_a_lost_warning_is_thrown_out_but_an_unsent_one_counts(self):
        run = self.one_run((SCOUT, 5, None))
        run.events = [e for e in run.events if e['event'] != 'warning_arrived']
        self.assertEqual(self.judged(run)[0].reasons, ['radio_packet_lost'])
        run.events = []
        run.gusts[0]['warning_sent_shared_us'] = ''
        self.assertEqual(self.judged(run)[0].state, 'valid')
        self.assertIn('never sent. It still counts', self.problems(run))

    def test_blank_positions_count_as_lost_tracking(self):
        run = self.one_run((MEDIUM, 5, None))
        scout = run.samples['1', 'scout']
        scout['x_m'][60:64] = np.nan
        self.assertEqual(self.judged(run)[0].reasons, ['tracking_lost'])

    def test_an_unknown_limit_stops_instead_of_guessing(self):
        run = self.one_run((MEDIUM, 5, None))
        limits = self.settings.changed({'limits.max_tilt_deg': 'unknown: a test'})
        with self.assertRaisesRegex(SettingUnknown, 'max_tilt_deg'):
            judge(blind(run, run.gusts[0], limits), limits)

    def test_gusts_from_the_simulator_pass(self):
        """The real log writer and this reader have to agree."""
        for test, path in (('T1', 'line'), ('T5', 'circle'), ('T6', 'helix')):
            settings = sim_settings({'run.test': test, 'run.path': path, 'run.gust_type': 'G-slow'})
            run = load_run(run_gust(settings, self.folder))
            decision = self.judged(run)[0]
            self.assertEqual((decision.state, decision.details), ('valid', []))
            self.assertEqual(self.problems(run), '')
            zero = float(run.gusts[0]['flap_switch_shared_us'])
            drone = run.samples['1', 'follower']
            found = measure(drone | {'t': (drone['t_us'] - zero) / 1e6}, self.settings)
            self.assertGreater(found['peak_cm'], found['average_cm'])


class CheckerTest(FolderTest):

    def two(self, break_it=None):
        return self.one_run((MEDIUM, 5, None), (MEDIUM, 5, None), (MEDIUM, 5, None),
                            break_it=break_it)

    def test_a_good_run_has_no_problems(self):
        self.assertEqual(self.problems(self.two()), '')

    def test_problems_are_named(self):
        def drop_a_gust(folder):
            path = os.path.join(folder, 'gusts.csv')
            with open(path) as f:
                lines = f.readlines()
            with open(path, 'w') as f:
                f.writelines(lines[:2] + lines[3:])

        def cut_a_line(folder):
            with open(os.path.join(folder, 'samples.csv'), 'a') as f:
                f.write('3,follower,12')
        for break_it, words in (
                (drop_a_gust, 'gust 2 has no row'),
                (cut_a_line, '1 damaged rows'),
                (lambda f: change_box(f, 'gusts', 1, 'gust_number', '1'), 'used 2 times'),
                (lambda f: change_box(f, 'gusts', 0, 'spacing_m', ''), 'empty boxes'),
                (lambda f: change_box(f, 'clocks', 1, 'uncertainty_us', '19000'), 'off by 19.0 ms'),
                (lambda f: change_box(f, 'gusts', 2, 'flap_switch_shared_us', '9'), 'backward'),
                (lambda f: os.remove(os.path.join(f, 'clocks.csv')), 'clocks.csv is missing')):
            with self.subTest(words):
                run = self.two(break_it)
                self.assertIn(words, self.problems(run))
                shutil.rmtree(run.folder)

    def run_main(self, *words):
        with redirect_stdout(io.StringIO()) as screen:
            main(list(words))
        return screen.getvalue()

    def test_checking_never_changes_a_raw_file(self):
        raw, out = os.path.join(self.folder, 'raw'), os.path.join(self.folder, 'out')
        os.mkdir(raw)
        folder, self.folder = self.folder, raw
        self.two()
        self.folder = folder
        before = fingerprint(raw)
        screen = self.run_main('check', raw, '--out', out)
        self.assertEqual(fingerprint(raw), before)
        self.assertIn('3 valid', screen)
        self.assertNotIn('benefit', screen.lower())
        self.assertFalse(glob.glob(os.path.join(out, 'answers*')))

    def test_output_can_not_go_in_the_raw_folder(self):
        self.two()
        for out in (self.folder, os.path.join(self.folder, 'out')):
            with self.assertRaisesRegex(SystemExit, 'inside the raw folder'):
                self.run_main('check', self.folder, '--out', out)

    def test_an_edited_raw_file_shows_up_every_time(self):
        raw, out = os.path.join(self.folder, 'raw'), os.path.join(self.folder, 'out')
        folder, self.folder = self.folder, raw
        os.mkdir(raw)
        run = self.two()
        self.folder = folder
        self.assertNotIn('earlier check', self.run_main('check', raw, '--out', out))
        change_box(run.folder, 'gusts', 0, 'block_number', '9')
        for _ in range(2):
            self.assertIn('gusts.csv changed since', self.run_main('check', raw, '--out', out))
        os.remove(os.path.join(run.folder, 'wind.csv'))
        self.assertIn('wind.csv is missing since', self.run_main('check', raw, '--out', out))

    def test_a_flight_with_one_condition_is_reported(self):
        mixed = self.one_run((MEDIUM, 5, None), (SCOUT, 5, None))
        self.assertEqual(one_condition_flights([mixed], self.settings), [])
        shutil.rmtree(mixed.folder)
        self.assertEqual(len(one_condition_flights([self.two()], self.settings)), 1)

    def test_the_same_run_twice_or_mixed_with_real_is_refused(self):
        raw = os.path.join(self.folder, 'raw')
        run = self.two()
        name = os.path.basename(run.folder)
        shutil.copytree(run.folder, os.path.join(raw, 'a', name))
        shutil.copytree(run.folder, os.path.join(raw, 'b', name))
        out = os.path.join(self.folder, 'out')
        with self.assertRaisesRegex(SystemExit, 'there twice'):
            self.run_main('check', raw, '--out', out)
        shutil.rmtree(os.path.join(raw, 'b'))
        real = os.path.join(raw, '2027-01-02_T1_run01')
        shutil.copytree(run.folder, real)
        for row in range(3):
            change_box(real, 'gusts', row, 'simulated', '0')
        with self.assertRaisesRegex(SystemExit, 'mixed'):
            self.run_main('check', raw, '--out', out)

    def test_real_practice_gusts_never_count(self):
        for purpose, counted in (('practice', 0), ('calibration', 0), ('main', 1)):
            run = self.two()
            gusts = len(run.gusts)
            run.name = '2027-01-02_T1_run01'
            for gust in run.gusts:
                gust['simulated'] = '0'
            run.settings.setdefault('run', {})['purpose'] = purpose
            self.assertEqual(len(decide([run], self.settings)), counted * gusts)
            said = any('none of its gusts count' in p.what for p in run.problems)
            self.assertEqual(said, not counted)
            shutil.rmtree(run.folder)

    def test_real_results_wait_for_approval_and_for_all_gusts(self):
        full = [{'tried': 80, 'still_needed': 0, 'target': 80}]
        short = [{'tried': 40, 'still_needed': 40, 'target': 80}]
        approved = load().changed({'analysis.approved_by': 'a test'})
        with self.assertRaisesRegex(Stop, 'approve'):
            ready_for_results(full, False, load(), False)
        with self.assertRaisesRegex(Stop, 'short of 80'):
            ready_for_results(short, False, approved, False)
        ready_for_results(short, False, approved, True)
        run = self.two()
        run.settings = {'limits': {'max_tilt_deg': 20}, 'analysis': {'approved_by': 'nobody'}}
        same = SimpleNamespace(name='later', settings={
            'limits': {'max_tilt_deg': 20}, 'analysis': {'approved_by': 'someone'}})
        self.assertEqual(changed_settings([run, same]), [])
        same.settings['limits'] = {'max_tilt_deg': 25}
        with self.assertRaisesRegex(Stop, 'have to stay the same'):
            ready_for_results(full, False, approved, True, changed_settings([run, same]))
        ready_for_results(full, False, approved, False)

    def test_a_main_test_with_no_gusts_yet_also_blocks_results(self):
        approved = load().changed({'analysis.approved_by': 'a test'})
        done = {'tried': 80, 'still_needed': 0, 'target': 80, 'group': 'main'}
        missing = {'tried': 0, 'still_needed': 80, 'target': 80}
        ready_for_results([done, missing | {'group': 'spacing test'}], False, approved, False)
        with self.assertRaisesRegex(Stop, 'short of 80'):
            ready_for_results([done, missing | {'group': 'main'}], False, approved, False)

    def test_results_measured_as_push_wait_for_the_src(self):
        push = load().changed({'analysis.approved_by': 'a test', 'analysis.deviation': 'push'})
        with self.assertRaisesRegex(Stop, 'not allowed yet: push'):
            ready_for_results([], False, push, True)
        ready_for_results([], False, push.changed({'src.allowed_changes': ['push']}), True)

    def test_analysis_choices_can_not_change_after_the_gusts_were_flown(self):
        flown = load()
        run = SimpleNamespace(name='first', settings={'analysis': flown.group('analysis')})
        self.assertEqual(changed_since(
            [run], flown.changed({'analysis.approved_by': 'a test'})), [])
        found = changed_since([run], flown.changed({'analysis.deviation': '3d'}))
        self.assertEqual([p.run for p in found], ['first'])
        self.assertIn('deviation', found[0].what)


class KnownAnswerTest(FolderTest):
    """Hide an answer in pretend data, then see if the analysis finds it."""

    def test_raw_logs_give_back_every_planted_gust(self):
        planted = write_main_logs(self.folder, self.settings, per_condition=2)
        rows = decide([load_run(f) for f in sorted(glob.glob(self.folder + '/*'))], self.settings)
        valid = [r for r in rows if r['state'] == 'valid']
        self.assertEqual(len(valid), len(planted))
        self.assertEqual(len(rows) - len(valid), sum('fault' in p for p in planted))
        for row, truth in zip(valid, planted):
            self.assertEqual(row['condition'], truth['condition'])
            self.assertEqual(condition_of(row['_gust'], self.settings), truth['condition'])
            zero = float(row['_gust']['flap_switch_shared_us'])
            drone = row['_run'].samples[row['gust_number'], 'follower']
            found = measure(drone | {'t': (drone['t_us'] - zero) / 1e6}, self.settings)
            self.assertAlmostEqual(found['average_cm'], truth['average_cm'], delta=0.03)

    def miss_rate(self, name, truth, times=40, resample='gust', **data):
        """How often the 95% interval misses the true answer."""
        missed = 0
        for seed in range(times):
            gusts = pretend_gusts(self.settings, seed, **data)
            found = {e.name: e for e in Analysis(gusts, self.settings, resample=resample).main()}
            missed += not found[name].low <= truth <= found[name].high
        return missed / times

    def test_finds_the_planted_benefits(self):
        gusts = pretend_gusts(self.settings, 3)
        a = Analysis(gusts, self.settings)
        found = {e.name: e for e in a.main() + a.by_delay()}
        for name, truth in (('scout_pid_percent', 20), ('reference_learning_percent', 30),
                            ('learning_vs_pid_percent', 15), ('share_pid', 200 / 3),
                            ('slope_cm_per_100ms', -3 * 0.85 * 0.2 / 4.5)):
            self.assertLessEqual(found[name].low, truth, name)
            self.assertGreaterEqual(found[name].high, truth, name)
        self.assertGreater(found['scout_pid_percent'].low, 0)
        for way in a.crossing():
            self.assertTrue(way['low_ms'] <= 450 <= way['high_ms'], way)
            self.assertEqual(way['within_plan'], int(abs(way['crossing_ms'] - 450) <= 150))

    def test_error_bars_hold_the_truth_about_95_percent_of_the_time(self):
        for how in ('gust', 'flight'):
            self.assertLessEqual(self.miss_rate('scout_pid_percent', 20, resample=how), 0.15)

    def test_no_effect_is_not_called_an_effect(self):
        for how in ('gust', 'flight'):
            self.assertLessEqual(self.miss_rate('scout_pid_cm', 0, resample=how, effect=False),
                                 0.15)

    def test_unmixed_flights_fool_single_gusts_but_not_whole_flights(self):
        """Why every flight has to mix the conditions."""
        self.settings = self.settings.changed({'pretend.flight_spread': 0.25})
        bad = dict(effect=False, mixed=False)
        self.assertGreater(self.miss_rate('scout_pid_cm', 0, resample='gust', **bad), 0.30)
        self.assertLessEqual(self.miss_rate('scout_pid_cm', 0, resample='flight', **bad), 0.20)
        gusts = pretend_gusts(self.settings, 1, **bad)
        first = Analysis(gusts, self.settings).main()[0]
        self.assertIn('no flight had both sides', first.note)

    def test_tilt_discards_are_counted_for_each_main_test(self):
        warned = Condition('pid', 'scout', 0, 'G-slow', 'main')
        fast = MEDIUM._replace(gust='G-fast')
        run = self.one_run((MEDIUM, 5, 'tilt_limit'), (fast, 5, 'tilt_limit'), (MEDIUM, 5, None),
                           (warned, 5, 'tracking_lost'), (warned, 5, None),
                           (SCOUT, 5, 'tilt_limit'))       # SCOUT is late, so not a main test
        found = {row[0]: row[3:] for row in tilt_by_test(decide([run], self.settings),
                                                         self.settings)}
        self.assertEqual(found, {'T1': (2, 3), 'T2': (0, 2), 'T3': (0, 0), 'T4': (0, 0),
                                 'T5': (0, 0), 'T6': (0, 0)})

    def test_gusts_where_the_learning_switched_off_count_and_get_a_second_look(self):
        run = self.one_run((SCOUT, 5, None), (SCOUT, 5, None))
        run.gusts[0]['learning_off_reason'] = 'too_far'
        rows = decide([run], self.settings)
        self.assertEqual([(r['state'], r['learning_off']) for r in rows],
                         [('valid', 1), ('valid', 0)])
        self.assertEqual(sum(c['learning_switched_off'] for c in count_table(rows, self.settings)),
                         1)

        gusts = pretend_gusts(self.settings, 3)
        name = 'leave out gusts where the learning part switched off'
        self.assertNotIn(name, {x['look'] for x in second_looks(gusts, [], [], self.settings)})
        learning = [g for g in gusts if g['condition'].controller == 'learning']
        for gust in learning[::10]:
            gust['learning_off'] = 1
        found = {x['gusts'] for x in second_looks(gusts, [], [], self.settings)
                 if x['look'] == name}
        self.assertEqual(found, {len(gusts) - len(learning[::10])})
        for gust in learning:       # nothing would be left to compare with
            gust['learning_off'] = 1
        self.assertNotIn(name, {x['look'] for x in second_looks(gusts, [], [], self.settings)})

    def test_no_share_when_the_reference_does_not_help(self):
        a = Analysis(pretend_gusts(self.settings, 2, effect=False), self.settings)
        share = next(e for e in a.main() if e.name == 'share_pid')
        self.assertTrue(np.isnan(share.value))
        self.assertIn('no clear reference benefit', share.note)
        for way in a.crossing():      # and nothing can stop helping if it never helped
            self.assertTrue(np.isnan(way['crossing_ms']))
            self.assertIn('no clear benefit', way['note'])

    def test_each_gust_type_counts_the_same(self):
        """100 extra gusts of one type must not pull the combined answer."""
        gusts = pretend_gusts(self.settings, 1)
        for g in gusts:                      # no luck involved, so the answer is exact
            g['average_cm'] = true_average(g['condition'], self.settings)
        extra = [g | {'average_cm': g['average_cm']} for g in gusts
                 if g['condition'].gust == 'G-fast'] * 3
        one, more = (next(e.value for e in Analysis(x, self.settings).main()
                          if e.name == 'scout_pid_cm') for x in (gusts, gusts + extra))
        self.assertAlmostEqual(one, more)
        self.assertAlmostEqual(one, 0.2 * (3 + 8 + 5) / 3)

    def test_planned_counts_match_the_addendum(self):
        groups = wanted_conditions(self.settings)
        self.assertEqual([80 * len(groups[g]) for g in ('main', 'delay sweep', 'spacing test')],
                         [1440, 640, 240])

    def test_crossing_and_holm_by_hand(self):
        self.assertAlmostEqual(october_crossing([0, 100, 200], [2, 1, -1]), 150)
        self.assertTrue(np.isnan(october_crossing([0, 100, 200], [3, 2, 1])))
        self.assertTrue(np.isnan(october_crossing([0, 100, 200], [-1, -2, 1])))
        after = holm({'a': 0.01, 'b': 0.04, 'c': 0.03})
        self.assertEqual({k: round(v, 3) for k, v in after.items()},
                         {'a': 0.03, 'c': 0.06, 'b': 0.06})


class Phase0Test(FolderTest):

    def test_the_front_speed_comes_from_the_scout_and_follower_spots(self):
        def spot(gust, distance, height, travel_ms, wind=2.0, gusts=20):
            return {'gust_type': gust, 'fan_percent': 60, 'from_flaps_m': distance, 'y_m': 0.0,
                    'z_m': height, 'gusts': gusts, 'travel_ms': travel_ms, 'peak_m_s': wind}
        travel = [spot('G-fast', 0.75, 0.90, 500), spot('G-fast', 0.75, 1.20, 1),
                  spot('G-fast', 2.25, 1.20, 1750),         # 1.5 m in 1.25 s is 1.2 m/s, share 0.6
                  spot('G-slow', 0.75, 0.90, 500), spot('G-slow', 2.25, 1.20, 1250),   # share 1
                  spot('G-med', 0.75, 0.90, 500),           # never measured at the follower spot
                  spot('G-asym', 0.75, 0.90, 500), spot('G-asym', 2.25, 1.20, np.nan, gusts=0)]
        shares = phase0.front_speed_shares(travel, self.settings)
        self.assertEqual({k: round(v, 3) for k, v in shares.items()}, {'G-fast': 0.6, 'G-slow': 1.0})
        found = {r['setting']: r for r in phase0.suggested_settings(travel, None, [], self.settings)}
        share = found['warning.front_speed_share']
        self.assertEqual(share['value'], 0.8)
        self.assertIn('G-fast 0.60, G-slow 1.00', share['where_it_comes_from'])
        load().changed({'warning.front_speed_share': share['value']})

    def test_finds_the_planted_phase0_answers(self):
        write_phase0_logs(self.folder, self.settings)
        kinds = {}
        for folder in sorted(glob.glob(self.folder + '/*')):
            run = load_run(folder)
            kinds.setdefault(phase0.kind(run), []).append(run)

        travel = phase0.travel_times(kinds['travel'], self.settings)
        self.assertEqual(len(travel), 6)
        for row in travel:       # planted: 50 ms, then 2.5 m/s
            self.assertAlmostEqual(row['travel_ms'], 50 + 1000 * row['from_flaps_m'] / 2.5, delta=8)
            self.assertEqual((row['peaks_repeat'], row['gusts_never_felt']), (1, 0))

        window = phase0.battery_range(phase0.battery_gusts(kinds['battery'], self.settings),
                                      self.settings, times=100)
        self.assertAlmostEqual(window['bend_v'], 3.75, delta=0.06)
        self.assertGreaterEqual(window['min_usable_v'], 3.72)

        drift = {(r['path'], r['fan_pattern']): r for r in phase0.drift(kinds['path'],
                                                                       self.settings)}
        for path, still, windy in (('line', 1.0, 5.0), ('circle', 1.2, 5.5), ('helix', 1.4, 6.5)):
            self.assertAlmostEqual(drift[path, 'still air']['drift_cm'], still, delta=0.15)
            self.assertAlmostEqual(drift[path, 'all_on']['drift_cm'], windy, delta=0.3)

        maps = phase0.wind_maps(kinds['map'], self.settings)
        best, left_out = phase0.test_wind(list(drift.values()), maps, self.settings)
        self.assertEqual((best['fan_percent'], left_out), (60, []))
        self.assertIn(best['path'], ('line', 'circle', 'ellipse'))
        self.assertEqual({r['fan_pattern'] for r in maps},
                         {'all_on', 'half_on', 'diagonals', 'top_rows'})
        middle = next(r for r in maps if r['fan_pattern'] == 'all_on' and r['y_m'] == 0
                      and r['from_flaps_m'] == 0.75)
        self.assertAlmostEqual(middle['wind_m_s'], 2.5 * 0.925, delta=0.05)

    def wind_choice(self, paths, winds, **changes):
        """paths: (path, fan percent, spread over added drift). winds: fan percent -> m/s."""
        rows = [dict(path=p, fan_pattern='all_on', fan_percent=f, large=1, consistent=1, safe=1,
                     spread_over_added=s) for p, f, s in paths]
        maps = [dict(fan_pattern='all_on', fan_percent=f, from_flaps_m=0.75, y_m=0.0, z_m=0.90,
                     wind_m_s=w) for f, w in winds.items()]
        best, notes = phase0.test_wind(rows, maps, self.settings.changed(changes))
        return best and (best['path'], best['fan_percent']), ' '.join(notes)

    def test_helix_is_never_the_main_path(self):
        paths = [('helix', 40, 0.01), ('helix', 60, 0.01), ('line', 60, 0.20), ('circle', 60, 0.10)]
        best, notes = self.wind_choice(paths, {40: 2.5, 60: 3.0})
        self.assertEqual(best, ('circle', 60))
        self.assertIn('40%: only the helix passed', notes)
        best, _ = self.wind_choice(paths, {40: 2.5, 60: 3.0},
                                   **{'paths.main_test_paths': ['line', 'helix']})
        self.assertEqual(best, ('helix', 40))

    def test_scout_spot_needs_enough_wind(self):
        paths = [('line', 40, 0.1), ('line', 60, 0.1)]
        best, notes = self.wind_choice(paths, {40: 1.99, 60: 2.0})
        self.assertEqual(best, ('line', 60))
        self.assertIn('40%: a path passed, but the scout spot only gets 1.99 m/s', notes)
        best, notes = self.wind_choice(paths, {40: 1.6, 60: 1.9})
        self.assertIsNone(best)
        best, _ = self.wind_choice(paths, {40: 1.6}, **{'wind.scout_spot_at_least_m_s': 1.5})
        self.assertEqual(best, ('line', 40))

    def test_a_wind_nobody_measured_is_never_guessed(self):
        best, notes = self.wind_choice([('line', 40, 0.1), ('line', 60, 0.1)], {60: 2.5})
        self.assertIsNone(best)
        self.assertIn("40%: a path passed, but the wind at the scout spot wasn't measured", notes)

    def test_wind_has_to_add_at_least_2_cm(self):
        """Still air: 1 cm of drift that hardly changes, so 3 times its spread is far under 2 cm."""
        def added(windy_cm, **changes):
            runs = [mock.Mock(events=[], settings={'run': {
                'fan_percent': percent, 'fan_pattern': 'all_on', 'path': 'line'}}, drift=cm)
                for percent, cm in ((0, 1.0), (60, windy_cm))]
            drone = {name: np.zeros(3) for name in (
                'command_roll_deg', 'command_pitch_deg', 'x_m', 'y_m', 'command_x_m',
                'command_y_m')}
            with mock.patch.object(phase0, 'on_path', lambda run, _: [drone | {'cm': run.drift}]), \
                    mock.patch.object(phase0, 'laps', lambda d: [(d['cm'] + e, d['cm'])
                                                                 for e in (-0.01, 0, 0.01)]):
                rows = phase0.drift(runs, self.settings.changed(changes))
            return next(r['large'] for r in rows if r['fan_percent'] == 60)
        self.assertEqual((added(2.9), added(3.1)), (0, 1))
        self.assertEqual(added(2.9, **{'analysis.drift_at_least_m': 0.01}), 1)

    def test_a_steady_battery_test_finds_no_bend(self):
        dice = np.random.default_rng(1)
        rows = [{'battery_v': v, 'peak_cm': 10 + dice.normal(0, 1)}
                for v in np.linspace(4.15, 3.5, 40)]
        found = phase0.battery_range(rows, self.settings, times=100)
        self.assertIn('no clear change', found['note'])


class ControllerRecordingsTest(FolderTest):
    """The three recordings of item 13, with planted answers."""
    GUST = Condition('pid', 'none', 0, 'G-med', 'main')
    WARNED = GUST._replace(warning='reference')

    def record(self, what, fill, break_it=None):
        """One pretend recording. fill(run) writes what is in it."""
        run = PretendRun(self.folder, '2027-01-01_SIM-Phase0-%s_run01' % what, self.settings, 1)
        run.check_clocks()
        fill(run)
        run.finish()
        if break_it:
            break_it(run.log.folder)
        return load_run(run.log.folder)

    def brace(self, averages, faults=(), break_it=None):
        """averages: warning lean -> the average error of each of its gusts."""
        def fill(run):
            for lean, errors in averages.items():
                for error in errors:
                    run.gust(self.WARNED, error, volts=4.0, drones=('follower',), lean=lean)
            for lean in faults:
                run.gust(self.WARNED, 1.0, volts=4.0, drones=('follower',), lean=lean,
                         fault='tilt_limit')
        rows = decide([self.record('brace', fill, break_it)], self.settings)
        rows = [measured(r, self.settings) if r['state'] == 'valid' else r for r in rows]
        return *recordings.brace_leans(rows, self.settings), len(rows)

    def test_finds_the_planted_answers(self):
        write_phase0_logs(self.folder, self.settings)
        runs = {phase0.kind(r): r for r in map(load_run, glob.glob(self.folder + '/*'))}
        steps = recordings.step_delays([runs['steps']], self.settings)
        self.assertEqual([r['step_cm'] for r in steps], [-5, 5] * 10)
        for row in steps:
            self.assertEqual(row['why_not'], '')
            self.assertAlmostEqual(row['to_command_ms'], 15, delta=3)
            self.assertAlmostEqual(row['to_lean_ms'], 60, delta=3)
            self.assertEqual(row['clock_off_by_up_to_ms'], 0.9)

        rows = [measured(r, self.settings) for r in decide([runs['brace']], self.settings)]
        table, (best,) = recordings.brace_leans(rows, self.settings)
        self.assertEqual([(m['warning_lean_deg'], m['gusts']) for m in table],
                         [(lean, 5) for lean in range(6)])
        self.assertEqual((best['lowest_error_at_deg'], best['largest_lean_flown']), (3, 0))
        self.assertAlmostEqual(best['less_error_than_no_lean_percent'], 30, delta=5)
        self.assertLess(best['chance_it_is_luck'], 0.01)

        winds = recordings.scout_wind([runs['scout']], self.settings)
        self.assertEqual(len(winds), 10)
        for row in winds:
            self.assertAlmostEqual(row['estimate_later_by_ms'], 80, delta=8)
            # The highest of many noisy sensor readings is a little above the true peak, so the
            # estimate looks a few percent lower than the planted 10.
            self.assertAlmostEqual(row['peak_off_percent'], -12, delta=4)
            # Lining it up takes away the error from the timing, not the one from the size.
            self.assertLess(row['error_lined_up_m_s'], 0.6 * row['error_m_s'])

    def test_a_step_that_can_not_be_read_says_why(self):
        def hole(folder):
            path = os.path.join(folder, 'samples.csv')
            with open(path, newline='') as f:
                rows = list(csv.DictReader(f))
            with open(os.path.join(folder, 'events.csv'), newline='') as f:
                second = [float(e['sender_time_shared_us']) for e in csv.DictReader(f)][1]
            with open(path, 'w', newline='') as f:
                writer = csv.DictWriter(f, list(rows[0]))
                writer.writeheader()
                for row in rows:
                    after = float(row['sender_time_shared_us']) - second
                    if after > 1_500_000:            # the third step: the drone never leans
                        row['pitch_deg'] = 0
                    if not 0 < after < 120_000:
                        writer.writerow(row)
        rows = recordings.step_delays(
            [self.record('steps', lambda run: [run.jump(s) for s in (-0.05, 0.05, -0.05)], hole)],
            self.settings)
        self.assertEqual([r['why_not'] for r in rows], [
            '', 'readings are missing during the change', 'no clear change in the lean'])
        self.assertTrue(np.isnan(rows[1]['to_lean_ms']))
        self.assertIn('1 of 3 steps could be read', recordings.steps_in_words(rows)[0])

    def test_a_lean_that_does_nothing_is_not_called_helpful(self):
        dice = np.random.default_rng(4)
        table, answers, tried = self.brace({lean: dice.normal(4, 0.8, 5) for lean in range(6)})
        self.assertGreater(answers[0]['chance_it_is_luck'], 0.05)
        self.assertIn('not clear yet', ' '.join(recordings.brace_in_words(table, answers, tried)))

    def test_thrown_out_gusts_are_counted_but_not_averaged(self):
        table, answers, tried = self.brace({0: [4, 4.1], 5: [3, 3.1]}, faults=(5,))
        self.assertEqual([(m['warning_lean_deg'], m['gusts'], m['tried']) for m in table],
                         [(0, 2, 2), (5, 2, 3)])
        self.assertAlmostEqual(table[1]['average_cm'], 3.05, delta=0.1)
        words = ' '.join(recordings.brace_in_words(table, answers, tried))
        self.assertIn('2 of 3 gusts', words)
        self.assertIn('4 of 5 gusts counted', words)
        self.assertIn('largest lean flown', words)

    def test_no_comparison_without_gusts_that_had_no_lean(self):
        table, answers, tried = self.brace({2: [4, 4.1], 3: [3, 3.1]})
        self.assertTrue(np.isnan(answers[0]['lowest_error_at_deg']))
        self.assertIn('no comparison yet', recordings.brace_in_words(table, answers, tried)[0])

    def test_a_warning_that_came_too_late_is_reported(self):
        def late(folder):
            with open(os.path.join(folder, 'events.csv'), newline='') as f:
                row = [e['event'] for e in csv.DictReader(f)].index('warning_released')
            change_box(folder, 'events', row, 'detail', 'the gust already passed')
        table, *_ = self.brace({2: [4, 4.1]}, break_it=late)
        self.assertEqual(table[0]['warning_too_late'], 1)

    def test_a_scout_without_an_estimate_gives_no_answer(self):
        rows = recordings.scout_wind([self.record('scout', lambda run: run.gust(
            self.GUST, 4.0, drones=('scout',)))], self.settings)
        self.assertEqual(rows[0]['why_not'], 'the scout logged no wind estimate')
        self.assertTrue(np.isnan(rows[0]['error_m_s']))
        words = ' '.join(recordings.scout_in_words(rows, 1))
        self.assertIn('no answer', words)
        self.assertNotIn('nan', words)

    def test_the_sensor_is_never_guessed_across_a_hole(self):
        wind = {'t': np.array([0, 0.01, 0.02, 0.2, 0.21]), 'wind_m_s': np.array([0, 1, 2, 4, 5.])}
        found = recordings.wind_at(wind, np.array([-0.1, 0.005, 0.1, 0.205, 0.3]), 0.05)
        np.testing.assert_allclose(found, [np.nan, 0.5, np.nan, 4.5, np.nan])


class WholeThingTest(FolderTest):

    def test_one_command_goes_from_raw_logs_to_charts(self):
        with redirect_stdout(io.StringIO()) as screen:
            main(['demo', '--gusts', '3', '--out', self.folder])
        out = os.path.join(self.folder, 'tables_and_charts')
        self.assertIn('SIMULATED DATA', screen.getvalue())
        with open(os.path.join(out, 'summary.md')) as f:
            summary = f.read()
        self.assertTrue(summary.startswith('# SIMULATED DATA'))
        self.assertLess(summary.index('## Main test'), summary.index('- T1 (pid, no warning): '))
        self.assertLess(summary.index('- T6 (learning, reference warning): '),
                        summary.index('## Same answers'))
        for name in ('answers.csv', 'discards.csv', 'valid_gusts.csv', 'second_looks.csv',
                     'phase0_travel_time.csv', 'phase0_steps.csv', 'phase0_brace.csv',
                     'phase0_scout_wind.csv', 'benefit.png', 'delay.png', 'progress.png',
                     'phase0_wind_maps.png'):
            self.assertGreater(os.path.getsize(os.path.join(out, name)), 100, name)


class SafetyTest(unittest.TestCase):

    def test_analysis_can_not_reach_hardware(self):
        for file in glob.glob(os.path.join(REPO, 'analysis', '*.py')):
            with open(file) as f:
                self.assertNotRegex(f.read(), r'(?m)^\s*(import|from)\s+(cflib|serial|usb|socket)')


if __name__ == '__main__':
    unittest.main()
