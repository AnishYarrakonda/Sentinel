"""Breaks pretend data on purpose, to see if the analysis notices. No hardware is touched."""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from analysis import run_all  # noqa: E402
from analysis.discard import blind, judge  # noqa: E402
from analysis.logs import (Condition, changed_settings, changed_since, check_run,  # noqa: E402
                           load_run, same_gusts, target_changed, wanted_conditions, worth_knowing)
from analysis.phase0 import at_main_test_spot  # noqa: E402
from analysis.pretend_data import PretendRun  # noqa: E402
from analysis.results import Analysis, battery_effect  # noqa: E402
from analysis.run_all import (Stop, check, decide, fly_again, load_all,  # noqa: E402
                              ready_for_results)
from rig.plan import GustPlan  # noqa: E402
from rig.pretend import sim_settings  # noqa: E402
from shared.settings import load  # noqa: E402
from sim import stress_analysis as stress  # noqa: E402
from tests.test_gust_session import SessionCase  # noqa: E402
from warning import packets  # noqa: E402

PLAIN = Condition('pid', 'none', 0, 'G-slow', 'main')
SCOUT = Condition('learning', 'scout', 300, 'G-slow', 'main')
REFERENCE = Condition('pid', 'reference', 0, 'G-slow', 'main')


class BrokenLogs(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.settings = folder.name, sim_settings({'analysis.resamples': 500})

    def run_of(self, *conditions, name='2027-01-01_SIM-x_run01', **changes):
        made = PretendRun(self.folder, name, self.settings.changed(changes), 1)
        made.check_clocks()
        for condition in conditions:
            made.gust(condition, 5)
        made.finish()
        return load_run(made.log.folder)

    def states(self, run):
        found = [judge(blind(run, g, self.settings), self.settings) for g in run.gusts]
        return [(d.reasons or [d.state])[0] for d in found]

    def problems(self, run):
        check_run(run, self.settings)
        return ' / '.join(p.what for p in run.problems)

    def event(self, run, gust, seconds, what, sender='follower', number=''):
        zero = float(run.gusts[gust]['flap_switch_shared_us'])
        run.events.append({'event': what, 'sender': sender, 'gust_number': number, 'detail': '',
                           'sender_time_shared_us': str(zero + seconds * 1e6),
                           'arrival_time_shared_us': ''})

    def test_one_dropout_costs_one_gust(self):
        """The flight program numbers only the half of a dropout that is inside a window."""
        for lost, back in ((-1.1, -0.9), (3.9, 4.1), (-2.0, 5.0)):
            for drone in ('scout', 'follower'):
                run = self.run_of(PLAIN, PLAIN, PLAIN)
                for when, what in ((lost, 'tracking_lost'), (back, 'tracking_back')):
                    self.event(run, 1, when, what, drone, '2' if -1 <= when <= 4 else '')
                self.assertEqual(self.states(run), ['valid', 'tracking_lost', 'valid'])
                shutil.rmtree(run.folder)

    def test_a_dropout_that_never_ends_costs_every_gust_after_it(self):
        run = self.run_of(PLAIN, PLAIN, PLAIN)
        self.event(run, 1, 2.0, 'tracking_lost', number='2')
        self.assertEqual(self.states(run), ['valid', 'tracking_lost', 'tracking_lost'])

    def test_a_lost_message_costs_only_its_own_gust(self):
        run = self.run_of(PLAIN, SCOUT, PLAIN)
        self.event(run, 0, -4.0, 'warning_sent', 'scout')        # a false alarm that got lost
        self.assertEqual(self.states(run), ['valid'] * 3)
        self.event(run, 1, 1.0, 'warning_sent', 'scout', '2')    # the second message got lost
        self.assertEqual(self.states(run), ['valid', 'radio_packet_lost', 'valid'])
        self.event(run, 1, -3.0, 'warning_arrived')              # another message can't hide that
        self.assertEqual(self.states(run), ['valid', 'radio_packet_lost', 'valid'])

    def test_a_message_that_arrives_just_after_the_window_is_not_lost(self):
        run = self.run_of(SCOUT)
        self.event(run, 0, 3.99, 'warning_sent', 'scout', '1')
        self.event(run, 0, 4.01, 'warning_arrived')
        self.assertEqual(self.states(run), ['valid'])

    def test_mixed_up_labels(self):
        """Every label that the rest of the log can contradict."""
        for condition, changes, expected in (
                (SCOUT, {'added_delay_ms': '200'}, 'waited 300 ms'),
                (SCOUT, {'warning': 'reference', 'test': 'T6'}, 'came from the scout'),
                (REFERENCE, {'warning': 'scout', 'test': 'T2'}, 'came from the reference'),
                (SCOUT, {'warning': 'none', 'test': 'T4'}, 'no warning got one')):
            run = self.run_of(condition)
            run.gusts[0].update(changes)
            decision = judge(blind(run, run.gusts[0], self.settings), self.settings)
            self.assertEqual(decision.reasons, ['shuffle_failed'])
            self.assertIn(expected, decision.details[0])
            shutil.rmtree(run.folder)
        run = self.run_of(PLAIN)
        run.gusts[0].update(gust_type='G-fast', gust_open_ms='120')
        self.assertIn('close after 800 ms', self.problems(run))

    def test_things_a_person_has_to_hear_about(self):
        run = self.run_of(REFERENCE, SCOUT, PLAIN)
        self.assertEqual(self.problems(run), '')
        for name in ('sent', 'arrived', 'released'):
            run.gusts[0]['warning_%s_shared_us' % name] = ''
        told = float(run.gusts[1]['flap_command_shared_us'])
        run.gusts[1]['warning_sent_shared_us'] = str(told - 4e6)
        run.samples['3', 'scout']['arrival_time_shared_us'] += 3e6      # a clock that drifted
        self.event(run, 2, 5.0, 'clock_problem')
        self.event(run, 2, 9.0, 'gust_started', 'computer', '4')
        found = self.problems(run)
        for words in ('THE REFERENCE WARNING FAILED', 'false alarm: the warning was sent 4.0 s',
                      'scout readings seem to take 3008 ms', 'follower clock stopped being checked',
                      'gust 4 was started but has no row'):
            self.assertIn(words, found)

    def test_evidence_with_big_holes_is_undecided(self):
        run = self.run_of(PLAIN)
        wind = run.wind['1']['wind_m_s']
        keep = np.flatnonzero(run.wind['1']['t_us'] < float(
            run.gusts[0]['flap_command_shared_us']))[-1]
        saved, wind[:keep] = wind.copy(), np.nan            # one reading left before the gust
        self.assertEqual(self.states(run), ['undecided'])
        wind[:] = saved
        self.assertEqual(self.states(run), ['valid'])
        run.samples['1', 'follower']['command_x_m'][60:90] = np.nan
        self.assertEqual(self.states(run), ['undecided'])

    def test_repeated_gusts(self):
        run = self.run_of(PLAIN, PLAIN)
        copy = os.path.join(self.folder, '2027-01-02_SIM-x_run07')
        shutil.copytree(run.folder, copy)
        self.assertEqual(len(same_gusts([run, load_run(copy)])), 1)
        with self.assertRaisesRegex(Stop, 'count double'):
            load_all(self.folder, os.path.join(tempfile.gettempdir(), 'nowhere'))
        run.gusts[1]['gust_number'] = '1'
        self.assertEqual([r['state'] for r in decide([run], self.settings)], ['undecided'] * 2)

    def test_runs_flown_differently_are_not_pooled(self):
        first = self.run_of(PLAIN)
        for name, value in (('path', 'circle'), ('fan_percent', 80), ('fan_pattern', 'half_on'),
                            ('warning_route', 'drone_to_drone'), ('scout_moves', False)):
            other = self.run_of(PLAIN, name='2027-01-02_SIM-x_run01', **{'run.' + name: value})
            self.assertIn('run.' + name, changed_settings([first, other])[0].what)
            shutil.rmtree(other.folder)
        other = self.run_of(PLAIN, name='2027-01-02_SIM-x_run01', **{
            'run.scout_drone': 'Drone 1', 'run.follower_drone': 'Drone 2', 'run.spacing': 'near'})
        self.assertEqual(changed_settings([first, other]), [])       # allowed, but said out loud
        self.assertEqual(len(worth_knowing([first, other])), 2)

    def test_limits_can_not_change_after_the_gusts_were_flown(self):
        unknown = {'gusts.G-med.travel_time_near_ms': 'unknown: not measured'}
        run = self.run_of(PLAIN, **unknown)
        self.assertEqual(changed_since([run], self.settings), [])    # filled in later, never used
        for name, value in (('limits.max_pre_gust_wind_m_s', 9.0), ('battery.min_usable_v', 3.0),
                            ('gusts.G-slow.open_ms', 700)):
            found = changed_since([run], self.settings.changed({name: value}))
            self.assertIn(name, found[0].what)
        self.assertEqual(target_changed([run], self.settings), [])
        self.assertEqual(len(target_changed([run], self.settings.changed(
            {'gusts_needed.per_condition': 40}))), 1)

    def test_results_stop_if_the_target_changed_after_a_main_test(self):
        run = self.run_of(PLAIN)
        for early in ([], ['--early']):
            for target, answer in ((40, 'Addendum 1 only allows that before'), (80, 'got through')):
                now = self.settings.changed({'gusts_needed.per_condition': target,
                                             'analysis.approved_by': 'a test'})
                with mock.patch.multiple(
                        run_all, load_all=lambda *_: ([run], False, now),
                        check=lambda *_: ([{'phase0': ''}], []), do_phase0=lambda *_: [],
                        results=mock.Mock(side_effect=Stop('got through'))):
                    with self.assertRaisesRegex(SystemExit, answer):
                        run_all.main(['results', 'x', '--out', self.folder, *early])

    def test_a_condition_that_lost_too_many_gusts_blocks_results(self):
        approved = load().changed({'analysis.approved_by': 'a test'})
        row = {'tried': 120, 'still_needed': 0, 'target': 80, 'condition': 'x',
               'refly_whole_condition': 1}
        with self.assertRaisesRegex(Stop, 'section 26'):
            ready_for_results([row], False, approved, False)
        ready_for_results([row], False, approved, True)          # --early marks everything

    def test_cutting_the_reference_delays_does_not_block_results(self):
        cut = self.settings.changed({'gust_schedule.delay_sweep_reference_ms': []})
        self.assertEqual([len(wanted_conditions(s)['delay sweep']) for s in (self.settings, cut)],
                         [8, 6])

    def test_wind_limit_uses_only_the_main_test_spot(self):
        def wind(x, y, z):
            return {'x_m': np.full(5, x), 'y_m': np.full(5, y), 'z_m': np.full(5, z)}
        self.assertTrue(at_main_test_spot(wind(0, 0.2, 0.9), self.settings))
        self.assertFalse(at_main_test_spot(wind(1.5, 0, 1.2), self.settings))


class FlightAndAnalysisAgree(SessionCase):
    """If the flight program says a gust is fine and the analysis throws it out, nobody flies it
    again. So the real flight code runs here, something breaks, and both have to say the same."""

    TESTS = [('T2', 'G-fast', 0), ('T1', 'G-fast', 0), ('T5', 'G-slow', 0)]

    def after_switch(self, *when):
        """when: (gust, seconds after its flaps are open, what to do to the drones)."""
        def break_it(pretend, links, flight):
            world, seen = pretend.world, {'gusts': 0, 'open': False}

            def look():
                is_open = pretend.wall.flaps_open(world.now_us) >= 1
                if is_open and not seen['open']:
                    seen['gusts'] += 1
                    for gust, seconds, action in when:
                        if gust == seen['gusts']:
                            world.after(seconds * 1e6, lambda action=action: action(links))
                seen['open'] = is_open
            world.every(1000, look)
        return break_it

    def both_say(self, break_it, changes=None):
        """[(flight's reason, analysis's reasons)] for every gust that was tried."""
        raw = os.path.join(self.folder, 'raw')
        shutil.rmtree(raw, ignore_errors=True)
        out = tempfile.mkdtemp(dir=self.folder)
        self.gust_plan = self.plan(*self.TESTS)
        gusts = self.fly(self.gust_plan, 3, changes, break_it)
        shutil.copytree(self.log.folder, os.path.join(raw, self.log.run_name))
        with contextlib.redirect_stdout(io.StringIO()):
            runs, _, settings = load_all(raw, out)
            rows, _ = check(runs, settings.changed(changes or {}), out, 'test')
        self.runs = runs
        self.assertEqual(fly_again(rows), [])
        return [(g['discard_reason'], r['reasons']) for g, r in zip(gusts, rows)]

    def lose_message(self, number):
        def break_it(pretend, links, flight):
            app, count = links['follower'].app, []
            hear = app.hear_computer

            def hear_most(data):
                count.extend([1] if data[:1] == packets.DELIVER else [])
                if data[:1] != packets.DELIVER or len(count) != number:
                    hear(data)
            app.hear_computer = hear_most
        return break_it

    def test_a_gap_in_either_drones_readings(self):
        for role, reason in (('scout', 'tracking_lost'), ('follower', 'radio_packet_lost')):
            said = self.both_say(self.after_switch(
                (2, 1.0, lambda links: setattr(links[role], 'silent', True)),
                (2, 1.1, lambda links: setattr(links[role], 'silent', False))))
            self.assertEqual(said, [('', []), (reason, [reason]), ('', []), ('', [])])

    def test_lighthouse_lost_at_the_end_of_a_window(self):
        said = self.both_say(self.after_switch(
            (2, 3.9, lambda links: setattr(links['scout'], 'blind', True)),
            (2, 4.1, lambda links: setattr(links['scout'], 'blind', False))))
        self.assertEqual(said, [('', []), ('tracking_lost', ['tracking_lost']), ('', []), ('', [])])

    def test_either_message_of_a_warning_lost(self):
        for number in (1, 2):
            said = self.both_say(self.lose_message(number))
            self.assertEqual(said, [('radio_packet_lost', ['radio_packet_lost'])] + 3 * [('', [])])

    def test_battery_just_over_the_limit_before_the_wait(self):
        said = self.both_say(None, {'battery.max_usable_v': 4.10})
        self.assertEqual(said[0], ('battery_out_of_range', ['battery_out_of_range']))
        self.assertEqual(said[-1], ('', []))

    def test_a_dead_wind_sensor_ends_the_session(self):
        def unplug(pretend, links, flight):
            pretend.boards['arduino'].wind_sensor = 'unplugged'
        with contextlib.redirect_stdout(io.StringIO()):
            self.fly(self.plan(*self.TESTS), 3, None, unplug)
        self.assertIn('no wind reading', self.reason)
        self.check_safe()


class BackInLine(SessionCase):
    def test_gusts_the_analysis_threw_out_get_flown_again(self):
        plan = self.plan(('T1', 'G-fast', 0), ('T2', 'G-fast', 0), ('T3', 'G-fast', 0))
        for n in (1, 2, 3):
            plan.note(n, 'run', n, None)
        rows = [{'run': 'run', 'gust_number': '2', 'reason': 'wind_before_gust'},
                {'run': 'another plan', 'gust_number': '1', 'reason': 'tilt_limit'}]
        self.assertEqual(plan.redo_all(rows), ([2], 1))
        again = GustPlan(plan.file)
        self.assertEqual(again.next()['planned_number'], 2)
        self.assertEqual(again.redo_all(rows), ([], 1))          # safe to do twice
        again.note(2, 'later', 1, None)
        self.assertEqual(again.redo_all(rows), ([], 1))


class KnownAnswers(unittest.TestCase):
    def setUp(self):
        self.settings = sim_settings({'analysis.resamples': 500})

    def late_harm(self, benefits):
        """benefits: the share removed at each delay. Same gusts, no luck."""
        gusts = stress.experiment(self.settings, 1, 'sweep', gust_spread=0.05, flight_spread=0)
        for g in gusts:
            c = g['condition']
            if c.controller == 'learning' and c.gust == 'G-fast' and c.warning == 'scout':
                g['average_cm'] *= (1 - benefits[c.delay_ms // 100]) / (
                    1 - 0.2 * (1 - c.delay_ms / 450))
        a = Analysis(gusts, self.settings)
        crossings = a.crossing()
        return crossings[0], next(r for r in a.october_leftovers(crossings)
                                  if r['name'] == 'late_warning_harm')

    def test_a_warning_that_hurts_is_never_called_not_testable(self):
        for benefits in ([-0.3] * 7, [0.002, -0.05, -0.1, -0.2, -0.3, -0.3, -0.3]):
            crossing, late = self.late_harm(benefits)
            self.assertNotIn('not testable', late['note'])
            self.assertLess(late['p_one_sided'], 0.01)
        crossing, late = self.late_harm([0.3] * 7)
        self.assertIn('not testable', late['note'])
        self.assertTrue(np.isnan(crossing['crossing_ms']))

    def test_does_the_battery_change_the_benefit(self):
        gusts = stress.experiment(self.settings, 2, gust_spread=0.05)
        for i, g in enumerate(gusts):
            g['follower_battery_v'] = 4.1 - 0.03 * (i % 11)
            # Without a warning the error grows 1 cm for each 0.1 V. With one it doesn't.
            if g['condition'].warning == 'none':
                g['average_cm'] += 10 * (4.1 - g['follower_battery_v'])
        found = battery_effect(gusts, self.settings)[1]
        self.assertIn("scout's benefit", found['what'])
        self.assertAlmostEqual(found['value'], 1, delta=0.15)
        self.assertTrue(found['low'] < 1 < found['high'])

    def test_the_stress_program(self):
        """A tiny run. The real ones are in docs/stress-test.md."""
        rows = stress.experiment(self.settings, 1, 'sweep')
        self.assertEqual(len(rows), 80 * 26)
        self.assertEqual({r['condition'] for r in rows}, {
            c for name in ('main', 'delay sweep') for c in wanted_conditions(self.settings)[name]})
        off, holds, _ = stress.one_honest((self.settings, 'normal', True, 1))
        self.assertLess(abs(off), 10)
        self.assertEqual(stress.flight_time(110, 0, 11, 4, 8), (110, 10, 40 / 60, 2))


if __name__ == '__main__':
    unittest.main()
