"""The learned trust model, in simulation. These check the code, not how good the model is."""

import os
import re
import sys
import unittest

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, ROOT)

from sim import trust  # noqa: E402
from sim.trust_gusts import (MOST_TRUST, TRUST_STEPS, Always, fly, load_ranges,  # noqa: E402
                             plan_gust, random_gust, settings_for, still_guessed)

RANGES = load_ranges()


def made_up_set(count, seed):
    """Gusts where the right trust is easy to know: 0.5 if the warning is late, 1.5 if early."""
    dice = np.random.default_rng(seed)
    inputs = np.column_stack([dice.uniform(0, 600, count), dice.uniform(1, 3, count),
                              dice.uniform(0.75, 1.5, count)])
    right = np.where(inputs[:, 0] < 300, 0.5, 1.5)
    return inputs, 1 + np.abs(np.array(TRUST_STEPS)[None] - right[:, None])


class GustTests(unittest.TestCase):
    def test_the_same_seed_gives_the_same_flight(self):
        gust = random_gust(RANGES, 3)
        self.assertEqual(gust, random_gust(RANGES, 3))
        self.assertNotEqual(gust, random_gust(RANGES, 4))
        self.assertEqual(fly(gust, RANGES, [Always(1)]), fly(gust, RANGES, [Always(1)]))

    def test_followers_differ_only_in_trust(self):
        """Company in the same gust changes nothing, and equal trust means an equal flight."""
        gust = plan_gust(RANGES, 1, 'G-slow', 0)
        together = fly(gust, RANGES, [Always(0), Always(1), Always(1)])
        self.assertEqual(together['error_cm'][1], together['error_cm'][2])
        self.assertEqual(together['error_cm'][1], fly(gust, RANGES, [Always(1)])['error_cm'][0])
        self.assertLess(together['error_cm'][1], together['error_cm'][0])

    def test_zero_trust_means_no_lean_and_full_trust_stays_under_the_limit(self):
        gust = plan_gust(RANGES, 1, 'G-slow', 0) | {'wind_at_flaps_m_s': 3.0}
        leans = fly(gust, RANGES, [Always(0), Always(MOST_TRUST), Always(99)])['most_lean_deg']
        limit = settings_for(gust, RANGES).get('warning_response.max_lean_deg')
        self.assertEqual(leans[0], 0)
        self.assertGreater(leans[1], 0.9 * limit)
        self.assertLessEqual(max(leans), limit)

    def test_a_warning_that_comes_after_the_gust_is_ignored(self):
        gust = plan_gust(RANGES, 1, 'G-fast', 600, spacing_m=0.75) | {
            'wind_at_flaps_m_s': 3.0, 'front_speed_share': 1.1}
        flight = fly(gust, RANGES, [Always(0), Always(2)])
        self.assertIsNone(flight['inputs'])
        self.assertEqual(flight['error_cm'][0], flight['error_cm'][1])

    def test_the_policy_is_asked_once_and_only_gets_what_the_follower_knows(self):
        asked = []

        def policy(inputs):
            asked.append(inputs)
            return 1.0
        fly(plan_gust(RANGES, 1, 'G-slow', 100), RANGES, [policy])
        self.assertEqual(len(asked), 1)
        self.assertEqual(len(asked[0]), len(trust.INPUTS))

    def test_ranges_say_what_is_guessed_and_how_to_measure_it(self):
        self.assertTrue(still_guessed(RANGES))
        for name, r in RANGES.items():
            self.assertLess(r['low'], r['high'], name)
            self.assertIn(r['source'], ('GUESS', 'plan', 'measured'), name)
            self.assertTrue(r['measure'], name)
        measured = {name: r | {'source': 'measured'} for name, r in RANGES.items()}
        self.assertEqual(still_guessed(measured), [])


class ModelTests(unittest.TestCase):
    def test_no_gust_is_in_two_sets(self):
        firsts = sorted(trust.FIRST_SEED.values())
        self.assertGreaterEqual(min(b - a for a, b in zip(firsts, firsts[1:])), 100_000)

    def test_uphill_is_the_slope_of_the_error(self):
        errors = np.random.default_rng(1).uniform(0, 5, (50, len(TRUST_STEPS)))
        out = np.random.default_rng(2).uniform(0.01, 0.99, (50, 1))
        small = 1e-7
        slope = (trust.error_at(errors, MOST_TRUST * (out[:, 0] + small))
                 - trust.error_at(errors, MOST_TRUST * out[:, 0])) / small
        np.testing.assert_allclose(trust.uphill(out, errors)[:, 0], slope, rtol=1e-4, atol=1e-4)

    def test_it_learns_an_easy_answer_and_beats_any_fixed_trust(self):
        policy, _ = trust.train_net(made_up_set(600, 1), made_up_set(200, 2))
        inputs, errors = made_up_set(300, 3)
        learned = trust.error_at(errors, policy.many(inputs))
        fixed = trust.error_at(errors, np.full(300, trust.best_fixed(errors)))
        self.assertLess(learned.mean(), 1.15)          # 1.0 is perfect
        self.assertGreater(trust.better_by(fixed, learned)[1], 0)
        self.assertEqual(policy.net.count(), 31)

    def test_the_if_then_rule_finds_the_right_input_and_limit(self):
        rule = trust.best_if_then(*made_up_set(600, 1))
        self.assertEqual(trust.INPUTS[rule.which], 'time_left_ms')
        self.assertAlmostEqual(rule.limit, 300, delta=40)
        self.assertEqual((rule.below, rule.above), (0.5, 1.5))

    def test_trust_always_stays_in_its_range_and_survives_saving(self):
        policy, _ = trust.train_net(made_up_set(100, 1), made_up_set(50, 2))
        wild = [(1e6, 50, 9), (-1e6, 0, 0), (100, 2, 1)]
        self.assertTrue(all(0 <= policy(i) <= MOST_TRUST for i in wild))
        again = trust.TrustNet.from_dict(policy.to_dict())
        self.assertEqual([again(i) for i in wild], [policy(i) for i in wild])

    def test_it_says_so_when_the_model_loses(self):
        self.assertEqual(trust.verdict(1, 2), 'learned is better')
        self.assertEqual(trust.verdict(-1, 2), 'no clear difference')
        self.assertEqual(trust.verdict(-2, -1), 'learned is WORSE')


class SafetyTests(unittest.TestCase):
    def test_nothing_that_can_fly_uses_the_trust_model(self):
        """The plan: simulation only, never used in the main flights."""
        for folder in ('analysis', 'control', 'drones', 'estimator', 'firmware', 'flight', 'rig',
                       'shared', 'warning'):
            for place, _, names in os.walk(os.path.join(ROOT, folder)):
                for name in names:
                    if name.endswith('.py'):
                        with open(os.path.join(place, name), encoding='utf-8') as f:
                            self.assertIsNone(re.search(
                                r'sim\.trust|sim import[^\n]*\btrust|trust_gusts', f.read()),
                                os.path.join(place, name))


if __name__ == '__main__':
    unittest.main()
