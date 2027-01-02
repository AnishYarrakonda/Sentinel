"""Tests the shared code: settings, coordinates, clocks, warnings and logs."""

import os
import re
import sys
import tempfile
import unittest

REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, REPO)

from shared import coordinates, gust_log  # noqa: E402
from shared.clocks import ClockMatch, measure_offset  # noqa: E402
from shared.settings import (SettingUnknown, SettingWrong, check_run,  # noqa: E402
                             controller_and_warning, load)
from shared.warning import (LAYOUT, DelayQueue, GustWarning, arrival_time_ms, pack,  # noqa: E402
                            scout_front_speed, unpack)


def ready_settings(**run):
    """Settings a run could start with."""
    changes = {'run.fan_percent': 50, 'run.scout_battery_id': 'A', 'run.follower_battery_id': 'B',
               'warning.detect_above_m_s': 0.8, 'warning.watch_before_sending_ms': 60,
               'gusts.G-med.travel_time_main_ms': 900, 'gusts.G-med.travel_time_near_ms': 600,
               'gusts.G-med.reference_strength_m_s': 1.9, 'warning.radio_hop_ms': 9}
    changes.update({'run.' + name: value for name, value in run.items()})
    return load().changed(changes)


class SettingsTest(unittest.TestCase):

    def test_reads_a_value(self):
        self.assertEqual(load().get('limits.land_if_off_spot_m'), 0.30)

    def test_unknown_value_stops_with_how_to_find_it(self):
        with self.assertRaisesRegex(SettingUnknown, 'far_wall.*tape'):
            load().get('room.far_wall_from_flaps_m')

    def test_every_unknown_says_how_to_find_it(self):
        def look(group):
            for value in group.values():
                if isinstance(value, dict):
                    look(value)
                elif isinstance(value, str) and value.lower().startswith('unknown'):
                    self.assertRegex(value, r'^unknown: .{10,}')
        settings = load()
        for name in ('run', 'limits', 'battery', 'warning', 'room', 'gusts'):
            look(settings.group(name))

    def test_spelling_mistake_stops(self):
        for name in ('limits.land_if_off_spot', 'nothing', 'limits.land_if_off_spot_m.x'):
            with self.assertRaises(SettingWrong):
                load().get(name)
        with self.assertRaises(SettingWrong):
            load().changed({'run.tets': 'T2'})

    def test_changing_a_copy_leaves_the_original_alone(self):
        settings = load()
        self.assertEqual(settings.changed({'run.test': 'T6'}).get('run.test'), 'T6')
        self.assertEqual(settings.get('run.test'), 'T1')

    def test_six_tests_match_the_addendum(self):
        found = [controller_and_warning(ready_settings(test=t)) for t in
                 ('T1', 'T2', 'T3', 'T4', 'T5', 'T6')]
        self.assertEqual(found, [(c, w) for c in ('pid', 'learning')
                                 for w in ('none', 'scout', 'reference')])

    def test_gust_counts_add_up(self):
        settings = load()
        parts = [settings.get('gusts_needed.' + n) for n in ('main', 'delay_sweep', 'spacing_test')]
        self.assertEqual(sum(parts), settings.get('gusts_needed.total'))

    def test_run_choices_are_checked(self):
        check_run(ready_settings(test='T5', added_delay_ms=600))
        for wrong in (dict(test='T7'), dict(gust_type='G-low'), dict(path='square'),
                      dict(added_delay_ms=50), dict(warning_route='pigeon'),
                      dict(spacing='far'), dict(fan_percent=0), dict(fan_percent=101),
                      dict(scout_drone='Drone 1', follower_drone='Drone 1'),
                      dict(test='T1', added_delay_ms=100)):
            with self.subTest(wrong), self.assertRaises(SettingWrong):
                check_run(ready_settings(**wrong))

    def test_a_front_speed_that_makes_no_sense(self):
        for share in (0, -0.5, 2.5):
            with self.assertRaisesRegex(SettingWrong, 'front_speed_share'):
                check_run(ready_settings().changed({'warning.front_speed_share': share}))

    def test_real_run_stops_while_fan_speed_is_unknown(self):
        if load().is_unknown('run.fan_percent'):
            with self.assertRaises(SettingUnknown):
                check_run(load())

    def test_run_stops_early_if_a_number_it_needs_is_unknown(self):
        for test, name in (('T1', 'run.follower_battery_id'), ('T5', 'warning.detect_above_m_s'),
                           ('T3', 'gusts.G-med.travel_time_main_ms'),
                           ('T6', 'gusts.G-med.reference_strength_m_s'),
                           ('T3', 'warning.radio_hop_ms')):
            with self.subTest(name), self.assertRaisesRegex(SettingUnknown, name):
                check_run(ready_settings(test=test).changed({name: 'unknown: measure it'}))
        # The travel time has to be the one of this gust type and this spacing.
        with self.assertRaisesRegex(SettingUnknown, 'gusts.G-slow.travel_time_near_ms'):
            check_run(ready_settings(test='T3', gust_type='G-slow', spacing='near').changed(
                {'gusts.G-slow.travel_time_main_ms': 950}))
        # A test without a warning doesn't need the warning numbers.
        check_run(ready_settings(test='T1').changed({'warning.detect_above_m_s': 'unknown: x'}))


class CoordinatesTest(unittest.TestCase):

    def test_spots_are_the_planned_distance_from_the_flaps(self):
        settings = load()
        for spacing, from_flaps, behind in (('main', 2.25, 1.50), ('near', 1.50, 0.75)):
            changed = settings.changed({'run.spacing': spacing})
            x, y, z = coordinates.follower_spot(changed)
            self.assertAlmostEqual(coordinates.flap_distance_from_x(changed, x), from_flaps)
            self.assertAlmostEqual(coordinates.spacing_m(changed), behind)
            self.assertEqual((y, z), (0.0, 1.20))
        x, _, z = coordinates.scout_spot(settings)
        self.assertEqual((x, z), (0.0, 0.90))
        self.assertAlmostEqual(coordinates.flap_distance_from_x(settings, x), 0.75)

    def test_there_and_back(self):
        settings = load()
        self.assertEqual(coordinates.flaps_x(settings), -0.75)
        for x in (-0.75, 0.0, 1.5, 4.0):
            distance = coordinates.flap_distance_from_x(settings, x)
            self.assertAlmostEqual(coordinates.x_from_flap_distance(settings, distance), x)


class ClocksTest(unittest.TestCase):

    def test_offset_from_an_even_round_trip(self):
        check = measure_offset([(1000, 501_500, 2000)])
        self.assertEqual((check.offset_us, check.uncertainty_us), (500_000, 500))

    def test_uses_the_quickest_round_trip(self):
        slow, quick = (0, 9_000, 10_000), (20_000, 25_100, 20_200)
        self.assertEqual(measure_offset([slow, quick]).offset_us, 5_000)

    def test_true_offset_is_within_the_uncertainty(self):
        for there in (0, 100, 900, 1000):   # an uneven trip of 1000 in total
            check = measure_offset([(0, there + 70_000, 1000)])
            self.assertLessEqual(abs(check.offset_us - 70_000), check.uncertainty_us)

    def test_fast_clock_is_corrected_between_checks(self):
        match = ClockMatch()
        device = lambda shared: 500 + shared * 1.005   # noqa: E731  half a percent fast
        for shared in (0, 10_000_000):
            match.add([(shared, device(shared), shared)])
        for shared in (3_000_000, 14_000_000):   # between the checks, and after them
            self.assertAlmostEqual(match.to_shared_us(device(shared)), shared, delta=1)

    def test_counter_going_back_to_zero(self):
        wrap = 2 ** 32
        match = ClockMatch(wrap)
        start = wrap - 5_000_000            # goes back to zero after 5 seconds
        match.add([(0, start, 0)])
        match.add([(20_000_000, (start + 20_000_000) % wrap, 20_000_000)])
        # Also in the wrong order, because the flap times arrive after the gust
        for shared in (6_000_000, 4_000_000, 19_000_000):
            self.assertAlmostEqual(match.to_shared_us((start + shared) % wrap), shared, delta=1)

    def test_device_that_restarted_is_caught(self):
        for wrap in (None, 2 ** 32):
            match = ClockMatch(wrap)
            match.add([(0, 500_000_000, 0)])
            with self.assertRaisesRegex(ValueError, 'restarted'):
                match.add([(5_000_000, 2_000_000, 5_000_000)])

    def test_no_check_or_no_answer_stops(self):
        with self.assertRaises(ValueError):
            ClockMatch().to_shared_us(5)
        with self.assertRaises(ValueError):
            measure_offset([])


WARNING = GustWarning(7, 123_456, 123_516, 2.345, 2.5, -0.75, 0.012, 0.9)


class WarningTest(unittest.TestCase):

    def test_fits_both_routes(self):
        self.assertLess(len(pack(WARNING)), 60)       # drone to drone
        self.assertLessEqual(len(pack(WARNING)), load().get('warning.max_message_bytes'))

    def test_there_and_back(self):
        self.assertEqual(unpack(pack(WARNING)), WARNING)
        ended = GustWarning(7, 1, 2, 2.0, 2.0, 0.0, 0.0, 0.9, duration_ms=800, is_update=True)
        self.assertEqual(unpack(pack(ended)), ended)

    def test_bad_messages_are_refused(self):
        good = pack(WARNING)
        for bad in (b'', good[:-1], good + b'x', b'\x09' + good[1:]):
            with self.assertRaises(ValueError):
                unpack(bad)
        for strength in (-1.0, 70.0, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                pack(GustWarning(1, 0, 0, strength, 2.0, 0, 0, 0))

    def test_message_does_not_say_what_kind_it_is(self):
        self.assertEqual(LAYOUT.size, 24)
        names = ' '.join(GustWarning.__dataclass_fields__)
        self.assertNotRegex(names, 'reference|scout|test|source|type')

    def test_delay_queue_waits_exactly_the_added_delay(self):
        queue = DelayQueue(300)
        queue.put(b'one', 1000)
        queue.put(b'two', 1100)
        self.assertEqual(queue.take_ready(1299.9), [])
        self.assertEqual(queue.take_ready(1300), [b'one'])
        self.assertEqual(queue.take_ready(5000), [b'two'])
        self.assertEqual(queue.take_ready(9000), [])

    def test_no_added_delay_comes_out_right_away(self):
        queue = DelayQueue(0)
        queue.put(b'now', 50)
        self.assertEqual(queue.take_ready(50), [b'now'])

    def test_arrival_is_distance_over_speed(self):
        warning = GustWarning(1, 1000, 1050, 2.0, 2.0, 0.0, 0.0, 0.9)
        self.assertEqual(arrival_time_ms(load(), warning, 1.5), 1750)

    def test_a_slower_front_arrives_later(self):
        self.assertEqual(scout_front_speed(load(), 2.0), 2.0)       # Addendum 1: as fast as the wind
        half = load().changed({'warning.front_speed_share': 0.5})
        warning = GustWarning(1, 1000, 1050, 2.0, scout_front_speed(half, 2.0), 0.0, 0.0, 0.9)
        self.assertEqual(arrival_time_ms(half, warning, 1.5), 2500)

    def test_no_arrival_for_a_speed_that_makes_no_sense(self):
        for speed, follower_x in ((0.0, 1.5), (0.1, 1.5), (float('nan'), 1.5), (2.0, -0.1),
                                  (2.0, float('nan'))):
            warning = GustWarning(1, 1000, 1050, 2.0, speed, 0.0, 0.0, 0.9)
            self.assertIsNone(arrival_time_ms(load(), warning, follower_x))


class GustLogTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def gust(self, **changes):
        return dict.fromkeys(gust_log.GUST_COLUMNS) | {'valid': 1} | changes

    def test_writes_and_reads_back(self):
        with gust_log.RunLog(self.folder, '2027-01-02_T5_run01', load()) as log:
            log.write('gusts', self.gust(test='T5'))
        rows = gust_log.read(log.folder, 'gusts')
        self.assertEqual((rows[0]['test'], rows[0]['block_number']), ('T5', ''))
        self.assertIn('settings_used.json', os.listdir(log.folder))

    def test_a_gust_is_on_disk_before_the_run_ends(self):
        with gust_log.RunLog(self.folder, '2027-01-02_T5_run01', load()) as log:
            log.write('gusts', self.gust(test='T5'))
            self.assertEqual(len(gust_log.read(log.folder, 'gusts')), 1)

    def test_never_writes_over_a_run(self):
        gust_log.RunLog(self.folder, '2027-01-02_T5_run01', load()).close()
        with self.assertRaises(FileExistsError):
            gust_log.RunLog(self.folder, '2027-01-02_T5_run01', load())
        self.assertEqual(gust_log.next_run_name(self.folder, 'T5', '2027-01-02'),
                         '2027-01-02_T5_run02')

    def test_wrong_rows_and_names_are_refused(self):
        with self.assertRaises(ValueError):
            gust_log.RunLog(self.folder, 'my run', load())
        with gust_log.RunLog(self.folder, '2027-01-02_T5_run01', load()) as log:
            incomplete = self.gust()
            del incomplete['block_number']
            for row in (incomplete, self.gust(extra=1), self.gust(valid=None),
                        self.gust(valid=0), self.gust(valid=1, discard_reason='tilt_limit'),
                        self.gust(valid=0, discard_reason='looked odd')):
                with self.assertRaises(ValueError):
                    log.write('gusts', row)

    def test_every_time_from_a_device_also_has_an_arrival_time(self):
        for columns in (gust_log.EVENT_COLUMNS, gust_log.SAMPLE_COLUMNS, gust_log.WIND_COLUMNS):
            self.assertIn('arrival_time_shared_us', columns)
            self.assertTrue(any(re.fullmatch('(sender|sensor)_time_us', c) for c in columns))


if __name__ == '__main__':
    unittest.main()
