"""Gives the analysis pretend data with a known answer, and data with no effect.

No hardware is touched, and none of these numbers say anything about real drones.
"""

import csv
import io
import json
import os
import random
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

import numpy as np

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO)

from analysis import check_logs, phase0, pretend_data, run  # noqa: E402
from analysis.bootstrap import Groups, holm, interval, share_interval, smallest_effect_percent  # noqa: E402
from analysis.discard import blind, judge  # noqa: E402
from analysis.gust_table import build, same_limits  # noqa: E402
from analysis.load_logs import LogProblem, Run, find_runs  # noqa: E402
from analysis.measures import measure, path_direction, recovery_time  # noqa: E402
from analysis.results import (Results, first_crossing, key, line_crossing, planned_groups,  # noqa: E402
                              questions)
from shared.gust_log import DISCARD_REASONS  # noqa: E402
from shared.settings import SettingUnknown, load  # noqa: E402
from sim.run_gust import run_gust, sim_settings  # noqa: E402


def table_rows(effect, per_group, dice, flight_spread=0.0, one_test_per_flight=False, gusts=None):
    """Rows like build() makes, without writing any files. For testing the statistics."""
    settings = sim_settings()
    groups = [g for g in planned_groups(settings) if gusts is None or g[1] in gusts]
    rows = []
    order = [(g, b) for b in range(per_group) for g in groups]
    if one_test_per_flight:
        order.sort(key=lambda o: o[0][0])
    shift = {}
    for i, (group, block) in enumerate(order):
        near = group[3] < 1
        flight = '%s%d' % ('near' if near else 'main', i // 16)
        shift.setdefault(flight, np.exp(dice.normal(0, flight_spread)))
        test, gust, delay, spacing = group
        value = pretend_data.true_average(group, effect) * shift[flight] * (1 + dice.normal(0, 0.25))
        rows.append({'test': test, 'gust_type': gust, 'added_delay_ms': delay, 'spacing_m': spacing,
                     'flight': flight, 'valid': 1, 'reasons': '', 'bad_gust': 0, 'battery_v': 4.0,
                     'controller': 'pid' if test < 'T4' else 'learning', 'recovery_s': 2.0,
                     'average_cm': value, 'peak_cm': 3 * value, 'simulated': '1'})
    return rows, settings


class KnownAnswer(unittest.TestCase):
    """Raw pretend logs in, and the numbers we hid in them out."""

    @classmethod
    def setUpClass(cls):
        cls.place = tempfile.TemporaryDirectory()
        cls.raw = os.path.join(cls.place.name, 'raw')
        cls.truth = pretend_data.write_main(cls.raw, per_group=4, thrown_out=0.3, seed=3)
        cls.rows, cls.curves, cls.settings = build(cls.raw)
        cls.pairs = [(t, next(r for r in cls.rows if r['run_name'] == t['run_name']
                              and r['gust_number'] == str(t['gust_number']))) for t in cls.truth]

    @classmethod
    def tearDownClass(cls):
        cls.place.cleanup()

    def test_every_gust_measures_what_we_put_in(self):
        for truth, row in self.pairs:
            if truth['problem'] is None:
                self.assertAlmostEqual(row['average_cm'], truth['average_cm'], delta=0.002)
                self.assertAlmostEqual(row['average_along_cm'], 0.96 * truth['average_cm'], delta=0.01)
                self.assertAlmostEqual(row['average_across_cm'], 0.28 * truth['average_cm'], delta=0.01)

    def test_every_spoiled_gust_is_caught_for_the_right_reason(self):
        self.assertEqual({t['problem'] for t in self.truth}, set(pretend_data.PROBLEMS) | {None})
        for truth, row in self.pairs:
            self.assertEqual(row['reasons'], truth['problem'] or '', truth)
            self.assertEqual(key(row), truth['group'])

    def test_a_stopped_gust_counts_as_bad_as_the_stop_limit_when_kept(self):
        for truth, row in self.pairs:
            if truth['problem'] == 'stopped_early':
                self.assertGreater(row['kept_average_cm'], 15)
                self.assertGreaterEqual(row['kept_peak_cm'], 30)
            elif truth['problem'] == 'tilt_limit':
                self.assertAlmostEqual(row['kept_average_cm'], row['average_cm'])
            elif truth['problem']:
                self.assertNotIn('kept_average_cm', row)

    def test_labels_can_not_change_a_verdict(self):
        """Blind means blind: swap every label and nothing changes."""
        dice = random.Random(0)
        for place in find_runs(self.raw)[:3]:
            log = Run(place)
            for row in log.rows:
                fake = row | {'test': dice.choice(['T1', 'T5']), 'warning': dice.choice(['none', 'scout']),
                              'controller': 'x', 'gust_type': 'x', 'added_delay_ms': '600',
                              'block_number': '99', 'warning_released_shared_us': ''}
                data = log.gust_data(row)
                self.assertEqual(judge(blind(row, data), log.settings),
                                 judge(blind(fake, data), log.settings))
        self.assertFalse(set(blind(row, data)) & {'test', 'warning', 'controller', 'gust_type',
                                                  'added_delay_ms', 'spacing_m'})

    def test_reasons_come_from_the_allowed_list(self):
        self.assertLessEqual({x for r in self.rows for x in r['reasons'].split()}, set(DISCARD_REASONS))

    def test_checker_counts_and_leaves_raw_files_alone(self):
        def contents():
            out = {}
            for place in find_runs(self.raw):
                for name in os.listdir(place):
                    with open(os.path.join(place, name), 'rb') as f:
                        out[place, name] = f.read()
            return out
        before = contents()
        out = os.path.join(self.place.name, 'check')
        found, counts, discards = check_logs.check(self.raw, out)
        self.assertEqual([f for f in found if f['level'] == 'STOP'], [])
        self.assertEqual({c['valid'] for c in counts}, {4})
        self.assertEqual({c['still_needed'] for c in counts}, {76})
        self.assertEqual(len(discards), sum(t['problem'] is not None for t in self.truth))
        self.assertEqual(contents(), before)
        # Nothing in the checker's files gives away how well anything flew.
        for name in ('gusts_so_far.csv', 'thrown_out.csv'):
            with open(os.path.join(out, name)) as f:
                self.assertNotIn('_cm', f.read())

    def test_refuses_early_looks_at_real_data(self):
        with tempfile.TemporaryDirectory() as folder:
            first = find_runs(self.raw)[0]
            copy_run(first, folder, simulated='0')
            with self.assertRaisesRegex(LogProblem, 'fewer than 80'):
                run.run_main(folder, os.path.join(folder, 'out'))

    def test_refuses_to_mix_pretend_and_real(self):
        with tempfile.TemporaryDirectory() as folder:
            copy_run(find_runs(self.raw)[0], folder, simulated='0')
            copy_run(find_runs(self.raw)[1], folder)
            with self.assertRaisesRegex(LogProblem, 'Pretend and real'):
                build(folder)


def copy_run(source, folder, **changes):
    """Copy a run and change some columns of gusts.csv in the copy."""
    place = os.path.join(folder, os.path.basename(source))
    os.makedirs(place)
    for name in os.listdir(source):
        with open(os.path.join(source, name), newline='') as f, \
                open(os.path.join(place, name), 'w', newline='') as g:
            if name == 'gusts.csv':
                rows = csv.DictReader(f)
                writer = csv.DictWriter(g, rows.fieldnames)
                writer.writeheader()
                writer.writerows(r | changes for r in rows)
            else:
                g.write(f.read())
    return place


class Statistics(unittest.TestCase):
    def false_alarms(self, how, times=300, **more):
        """How often data with no effect at all still gives a "yes" or "the opposite"."""
        question = next(q for q in questions(sim_settings()) if q.name.startswith('Learning: scout'))
        alarms = 0
        for i in range(times):
            rows, _ = table_rows(pretend_data.NO_EFFECT, 24, np.random.default_rng(i), **more)
            rows = [r for r in rows if r['test'] in ('T4', 'T5') and r['added_delay_ms'] == 0]
            groups = Groups(rows, key, 'average_cm')
            draws = getattr(groups, 'draw_by_' + how)(400, i)
            low, high = interval(question.work_out(draws), 0.95)
            alarms += not low <= 0 <= high
        return alarms / times

    def test_no_effect_is_not_found(self):
        for how in ('gust', 'flight'):
            self.assertLess(self.false_alarms(how), 0.10)

    def test_one_test_per_flight_fools_the_gust_method(self):
        """Why the checker stops for it. Redrawing flights holds up much better."""
        case = {'flight_spread': 0.15, 'one_test_per_flight': True}
        self.assertGreater(self.false_alarms('gust', 100, **case), 0.15)

    def test_the_interval_holds_the_true_answer_about_95_percent_of_the_time(self):
        question = next(q for q in questions(sim_settings())
                        if q.name == 'Learning: improvement from the scout warning')
        for how in ('gust', 'flight'):
            hits = 0
            for i in range(300):
                rows, _ = table_rows(pretend_data.WITH_EFFECT, 24, np.random.default_rng(i), 0.05)
                rows = [r for r in rows if r['test'] in ('T4', 'T5') and r['added_delay_ms'] == 0]
                low, high = interval(question.work_out(
                    getattr(Groups(rows, key, 'average_cm'), 'draw_by_' + how)(400, i)), 0.95)
                hits += low <= 20 <= high
            self.assertGreater(hits / 300, 0.89, how)

    def test_all_the_answers_on_a_big_set(self):
        rows, settings = table_rows(pretend_data.WITH_EFFECT, 600, np.random.default_rng(5))
        results = Results(rows, settings.changed({'analysis.resamples': 400}))
        got = {r['question']: r for r in results.answers
               if r['measure'] == 'average deviation' and r['redrawn_by'] == 'gusts'}
        for name, true, slack in (
                ('Learning controller: improvement over PID, no warning', 20, 2),
                ('PID: improvement from the scout warning', 15, 2),
                ('PID: improvement from the reference warning', 25, 2),
                ('Learning: improvement from the scout warning', 20, 2),
                ("Learning: share of the reference warning's benefit that the scout gets", 66.7, 6),
                ('Does a scout warning help learning more than PID? (improvement, learning minus PID)', 5, 3)):
            self.assertAlmostEqual(got[name]['answer'], true, delta=slack, msg=name)
        self.assertAlmostEqual(results.crossing['crossing'], 450, delta=50)
        self.assertAlmostEqual(results.crossing['line_crossing'], 450, delta=40)
        main = got['Learning: scout warning minus no warning']
        self.assertEqual((main['as_expected'], main['status']), ('yes, as expected', 'approved'))
        self.assertEqual(got['Does a scout warning help learning more than PID? '
                             '(improvement, learning minus PID)']['status'], 'proposed')

    def test_only_the_approved_method_is_called_approved(self):
        rows, settings = table_rows(pretend_data.WITH_EFFECT, 10, np.random.default_rng(1))
        results = Results(rows, settings.changed({'analysis.resamples': 100}))
        for r in results.answers:
            if r['status'] == 'approved':
                self.assertEqual((r['measure'], r['redrawn_by']), ('average deviation', 'gusts'))

    def test_medium_gusts_never_reach_the_results(self):
        rows, settings = table_rows(pretend_data.WITH_EFFECT, 5, np.random.default_rng(1))
        rows.append(rows[0] | {'gust_type': 'G-med', 'average_cm': 1e6})
        results = Results(rows, settings.changed({'analysis.resamples': 50}))
        self.assertNotIn('G-med', {g[1] for g in results.means})

    def test_equal_weight_even_with_unequal_counts(self):
        rows, settings = table_rows(pretend_data.WITH_EFFECT, 6, np.random.default_rng(1))
        extra = [dict(r) for r in rows if r['gust_type'] == 'G-slow' for _ in range(5)]
        small = settings.changed({'analysis.resamples': 50})
        a, b = (Results(part, small).answers[0]['answer'] for part in (rows, rows + extra))
        self.assertAlmostEqual(a, b)

    def test_crossings(self):
        x = np.array([0., 100, 200])
        curves = np.array([[2., 1, -1], [2, 1, 0.5], [1, 0, -1]])
        np.testing.assert_allclose(first_crossing(x, curves), [150, np.nan, 100])
        np.testing.assert_allclose(line_crossing(x, np.array([[1., 0, -1], [1, 2, 3]])), [100, np.nan])

    def test_holm(self):
        np.testing.assert_allclose(holm([0.01, 0.04, 0.03]), [0.03, 0.06, 0.06])

    def test_share_interval(self):
        low, high = share_interval(0, 80, 0.95)      # known value for 0 of 80: 0 to 4.6%
        self.assertAlmostEqual(low, 0)
        self.assertAlmostEqual(high, 0.0458, places=3)

    def test_smallest_effect_matches_the_plan_check(self):
        self.assertAlmostEqual(smallest_effect_percent(0.3, 80, load()), 13.3, places=1)
        self.assertAlmostEqual(smallest_effect_percent(0.3, 240, load()), 7.7, places=1)


class Measures(unittest.TestCase):
    def part(self, t, spot, error):
        zero = np.zeros(len(t))
        return {'t': t, 'command_x_m': spot[0], 'command_y_m': spot[1], 'command_z_m': zero,
                'x_m': spot[0] + error[0], 'y_m': spot[1] + error[1], 'z_m': zero,
                'command_roll_deg': zero, 'command_pitch_deg': zero, 'roll_deg': zero, 'pitch_deg': zero}

    def test_a_push_along_the_path_still_counts(self):
        t = np.arange(-1, 4.001, 0.01)
        part = self.part(t, (0.3 * t, 0 * t), (0 * t + 0.05, 0 * t))
        got = measure(part, load())
        self.assertAlmostEqual(got['average_cm'], 5)
        self.assertAlmostEqual(got['average_along_cm'], 5)
        self.assertAlmostEqual(got['average_across_cm'], 0)

    def test_uneven_readings_do_not_count_extra(self):
        t = np.sort(np.concatenate([np.linspace(0, 1, 500), np.linspace(1.01, 4, 50)]))
        part = self.part(t, (0.3 * t, 0 * t), (np.where(t <= 1, 0.04, 0.0), 0 * t))
        self.assertAlmostEqual(measure(part, load())['average_cm'], 1, delta=0.05)

    def test_hover_uses_the_wind_direction(self):
        t = np.arange(0, 1, 0.1)
        ux, uy = path_direction(self.part(t, (0 * t, 0 * t), (0 * t, 0 * t)))
        self.assertTrue((ux == 1).all() and (uy == 0).all())

    def test_recovery(self):
        t = np.arange(0, 4.01, 0.01)
        self.assertAlmostEqual(recovery_time(t, np.where((t > 1) & (t < 2), 0.1, 0.0), 0.02, 0.5), 2, places=2)
        self.assertEqual(recovery_time(t, np.where(t > 1, 0.1, 0.0), 0.02, 0.5), float('inf'))
        self.assertTrue(np.isnan(recovery_time(t, 0 * t, 0.02, 0.5)))


class RealSimulatorLogs(unittest.TestCase):
    """The logs of sim/ go through the same code."""

    @classmethod
    def setUpClass(cls):
        cls.place = tempfile.TemporaryDirectory()
        cls.raw = os.path.join(cls.place.name, 'raw')
        for test in ('T1', 'T5'):
            run_gust(sim_settings({'run.test': test, 'run.gust_type': 'G-fast'}), cls.raw)

    @classmethod
    def tearDownClass(cls):
        cls.place.cleanup()

    def checked(self, **changes):
        with tempfile.TemporaryDirectory() as folder:
            place = copy_run(next(r for r in find_runs(self.raw) if 'T1' in r), folder, **changes)
            found, _, discards = check_logs.check(folder, os.path.join(folder, 'out'))
            # Changing a raw file afterward has to be noticed.
            with open(os.path.join(place, 'wind.csv'), 'a') as f:
                f.write('\n')
            again, _, _ = check_logs.check(folder, os.path.join(folder, 'out'))
        self.assertTrue(any('changed since' in f['what'] for f in again))
        return ' '.join(f['what'] for f in found if f['level'] == 'STOP'), discards

    def test_a_clean_run(self):
        rows, _, _ = build(self.raw)
        self.assertEqual([r['reasons'] for r in rows], ['', ''])
        self.assertTrue(all(0 < r['average_cm'] < 30 for r in rows))
        self.assertEqual(self.checked(), ('', []))

    def test_a_leaked_warning_is_caught(self):
        what, discards = self.checked(warning_sent_shared_us='1', warning_arrived_shared_us='2')
        self.assertIn('a warning was sent in a test without warnings', what)
        self.assertEqual(discards[0]['reasons'], 'shuffle_failed')

    def test_a_missing_gust_row_is_caught(self):
        self.assertIn('gust 1 has no row', self.checked(gust_number='2')[0])

    def test_a_log_that_stopped_halfway_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            place = copy_run(find_runs(self.raw)[0], folder)
            os.remove(os.path.join(place, 'clocks.csv'))
            found, _, _ = check_logs.check(folder, os.path.join(folder, 'out'))
        self.assertTrue(any('missing clocks.csv' in f['what'] for f in found))

    def test_unknown_limits_stop_the_judging(self):
        log = Run(find_runs(self.raw)[0])
        with self.assertRaises(SettingUnknown):
            judge(blind(log.rows[0], log.gust_data(log.rows[0])), load())

    def test_limits_have_to_stay_frozen(self):
        a = sim_settings()
        with self.assertRaisesRegex(LogProblem, 'max_tilt_deg changed'):
            same_limits([('one', a), ('two', a.changed({'limits.max_tilt_deg': 25}))])


class Phase0(unittest.TestCase):
    def test_finds_what_we_put_in(self):
        truth = pretend_data.PHASE0_TRUTH
        with tempfile.TemporaryDirectory() as folder:
            pretend_data.write_phase0(os.path.join(folder, 'raw'))
            out = os.path.join(folder, 'out')
            with redirect_stdout(io.StringIO()):
                got = run.run_phase0(os.path.join(folder, 'raw'), out)
            made = set(os.listdir(os.path.join(out, 'charts')))
        self.assertEqual(made, {'wind_maps.png', 'travel_time.png', 'drift.png', 'battery.png'})
        self.assertEqual([r['kind'] for r in got['runs']],
                         ['map'] * 5 + ['travel'] * 4 + ['laps'] * 28 + ['battery', 'spread'])
        for r in got['travel']:
            want = 1000 * r['from_flaps_m'] / truth['speed_m_s'] + truth['extra_ms']
            self.assertAlmostEqual(r['travel_ms'], want, delta=8)
            self.assertEqual(r['peaks_repeat'], 'yes')
        for r in got['drift']:
            if r['fan_pattern'] == 'all_on':
                self.assertAlmostEqual(r['added_drift_cm'], delta=0.15,
                                       second=truth['per_percent_cm'][r['path']] * r['fan_percent'])
        suggest = got['suggest']
        self.assertEqual((suggest['run.path'], suggest['run.fan_percent']), ('line', 30))
        self.assertAlmostEqual(suggest['battery.min_usable_v'], truth['battery_from_v'], delta=0.05)
        self.assertAlmostEqual(suggest['limits.max_pre_gust_wind_m_s'], 0.1, delta=0.01)
        self.assertAlmostEqual(got['spread'][0]['spread_percent'], 20, delta=6)

    def test_no_wind_gives_no_arrival(self):
        t = np.arange(-1, 4, 0.01)
        noise = np.random.default_rng(0).normal(0.1, 0.05, len(t))
        self.assertIsNone(phase0.arrival(t, noise, 1.0, 0.5))


class Commands(unittest.TestCase):
    def test_one_command_from_raw_logs_to_charts(self):
        with tempfile.TemporaryDirectory() as folder:
            raw, out = os.path.join(folder, 'raw'), os.path.join(folder, 'out')
            pretend_data.write_main(raw, per_group=3, changes={'analysis.resamples': 200})
            with redirect_stdout(io.StringIO()) as said:
                self.assertEqual(run.main(['main', raw, '--out', out]), 0)
            self.assertIn('SIMULATED DATA', said.getvalue())
            with open(os.path.join(out, 'results.md')) as f:
                self.assertIn('**SIMULATED DATA.**', f.read())
            self.assertEqual(len(os.listdir(os.path.join(out, 'charts'))), 6)

    def test_demo_never_deletes_a_folder_it_did_not_make(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, 'precious.txt'), 'w') as f:
                json.dump('keep me', f)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(run.main(['demo', '--out', folder]), 1)
            self.assertEqual(os.listdir(folder), ['precious.txt'])


if __name__ == '__main__':
    unittest.main()
