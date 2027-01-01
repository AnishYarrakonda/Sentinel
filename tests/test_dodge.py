"""The dodge or brace idea, in simulation. These check the code, not the idea."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

from sim.dodge import LONGEST_WAIT_S, fly_case, case  # noqa: E402


def fly(response='dodge', **other):
    return fly_case(case(response, **other))


class DodgeTests(unittest.TestCase):
    def test_with_time_to_spare_the_dodge_gets_out_and_comes_back(self):
        flight = fly(wind=1.5)
        self.assertFalse(flight['caught'])
        self.assertLess(flight['warned_s'], flight['clear_s'])
        self.assertLess(flight['clear_s'], flight['arrives_s'])
        self.assertLess(flight['wind_felt_m_s'], 0.4 * fly('nothing', wind=1.5)['wind_felt_m_s'])
        # It went back to flying its line before the end
        self.assertLess(flight['paused_s'], LONGEST_WAIT_S)
        self.assertLess(flight['downwind_end_cm'], 2)

    def test_a_later_warning_or_a_smaller_gap_leaves_less_time(self):
        spare = [fly(wind=2.0, **change)['spare_ms']
                 for change in ({}, {'delay': 200}, {'spacing': 'near'})]
        self.assertAlmostEqual(spare[0] - spare[1], 200, delta=40)
        self.assertGreater(spare[0], spare[2] + 200)

    def test_leaving_the_line_counts_against_the_dodge(self):
        flight = fly(wind=2.0)
        self.assertGreater(flight['peak_cm'], 100 * flight['climb_m'] - 3)
        self.assertLess(flight['downwind_peak_cm'], flight['peak_cm'] / 4)

    def test_the_gust_arrives_at_the_same_time_whatever_the_follower_does(self):
        times = {fly(response)['arrives_s'] for response in ('nothing', 'brace', 'dodge')}
        self.assertEqual(len(times), 1)
        # 2.25 m at 2.5 m/s is 0.90 s after the flaps start to move, and they take 0.08 s
        self.assertAlmostEqual(times.pop(), 0.90, delta=0.08)

    def test_bracing_uses_the_warning_and_stays_on_the_line(self):
        brace, nothing = fly('brace'), fly('nothing')
        self.assertIsNone(nothing['warned_s'])
        self.assertLess(brace['peak_cm'], nothing['peak_cm'])
        self.assertEqual(brace['paused_s'], 0)

    def test_a_1_second_average_warns_later_and_misses_the_fast_gust(self):
        now, slow = fly(), fly(window_s=1.0)
        self.assertGreater(slow['warned_s'], now['warned_s'] + 0.2)
        self.assertIsNotNone(fly(gust='G-fast')['warned_s'])
        self.assertIsNone(fly(gust='G-fast', window_s=1.0)['warned_s'])

    def test_a_false_alarm_still_costs_a_whole_dodge(self):
        dodge, brace = (fly(response, false_alarm=True) for response in ('dodge', 'brace'))
        self.assertIsNone(dodge['arrives_s'])
        self.assertEqual(dodge['wind_felt_m_s'], 0)
        self.assertGreater(dodge['average_cm'], 5 * brace['average_cm'])
        self.assertGreater(dodge['paused_s'], 1)

    def test_the_same_seed_gives_the_same_flight(self):
        self.assertEqual(fly(seed=3), fly(seed=3))


if __name__ == '__main__':
    unittest.main()
