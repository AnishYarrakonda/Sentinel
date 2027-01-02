"""Tests for Free flight: type go, drag the drone up, move it, drag it down. Pretend drones and a
stand-in for the radio. Simulation only: none of this has run on a real drone."""

import json
import math
import random
import unittest

from drone_app import setups
from drone_app.pilot import PAGE_GONE, Pilot
from flight import two_marks
from shared.settings import SettingWrong, load
from tests.stand_in_radio import switched_on
from tests.test_drone_app_real import RealPage
from tests.test_drone_control_app import Page, setup_for


class Hand:
    """A person who types go and then drags. after: what happens once it waits for the drag."""

    def __init__(self, page, after='lift'):
        self.page, self.number, self.after = page, 0, after
        before = page.hear

        def hear(kind, data):
            before(kind, data)
            if kind == 'info' and data['stage'] == 'armed' and not page.stages[:-1].count('armed'):
                if after == 'lift':
                    self.lift()
                elif after:
                    after(self)
        page.pilot.tell = hear

    def lift(self, height=0.15):
        self.page.pilot.hear('lift', {'height': height})

    def steer(self, **wish):
        self.number += 1
        self.page.pilot.hear('steer', wish | {'number': self.number})

    def drag_to(self, height):
        self.steer(height=height, dragged=True)


def free(after='lift', kind=Page, **more):
    page = kind(**more)
    return page, Hand(page, after)


def fly(page):
    """Runs it. The pilot only ever tells the page things, so that is where the hand listens."""
    return page.fly('free')


class GateTests(unittest.TestCase):
    def grounded(self, page, info, why):
        self.assertEqual(info['stage'], 'blocked')
        self.assertIn(why, info['why'])
        self.assertNotIn('flying', page.stages)
        self.assertLess(page.drone.position[2], 0.01)

    def test_go_and_then_a_drag_takes_off(self):
        page, _ = free()
        info = fly(page)
        self.assertEqual(page.stages, ['listening', 'asking', 'armed', 'flying', 'landing', 'over'])
        self.assertEqual(info['result']['title'], 'Time was up. It landed')
        self.assertTrue(page.drone.landed_softly and page.drone.locked)
        self.assertAlmostEqual(max(f['p'][2] for f in page.frames), 0.4, delta=0.05)

    def test_go_alone_runs_out(self):
        page, _ = free(None)
        began = {}
        page.pilot.show = self.note_times(page, began)
        self.grounded(page, fly(page), 'within 10 seconds')
        self.assertAlmostEqual(began['blocked'] - began['armed'], 10, delta=0.3)

    def note_times(self, page, began):
        show = page.pilot.show

        def noted(**news):
            began.setdefault(news.get('stage'), page.pilot.clock())
            return show(**news)
        return noted

    def test_a_drag_without_go_does_nothing(self):
        page = Page(go=None)
        hand = Hand(page, None)
        page.answer = lambda: None
        show = page.pilot.show

        def noted(**news):
            show(**news)
            if news.get('stage') == 'asking':
                hand.lift(0.3)
                page.pilot.hear('line', {'text': 'go'})      # the drag came first, so it's old
        page.pilot.show = noted
        self.grounded(page, fly(page), 'within 10 seconds')

    def test_what_throws_the_go_away(self):
        def after(action):
            def both(hand):
                action(hand)
                hand.lift()               # too late
            return both
        cases = {'press': lambda hand: hand.page.press(),
                 'second go': lambda hand: hand.page.pilot.hear('line', {'text': 'go'}),
                 'Terminal ENTER': lambda hand: hand.page.typed.append('\n'),
                 'Terminal go': lambda hand: hand.page.typed.append('go\n')}
        for name, action in cases.items():
            with self.subTest(name):
                page, _ = free(after(action))
                self.grounded(page, fly(page), 'typed or pressed before')

    def test_a_press_after_the_drag_but_in_the_same_moment_wins(self):
        page, _ = free(lambda hand: (hand.lift(), hand.page.press()))
        self.grounded(page, fly(page), 'typed or pressed before')

    def test_cancel(self):
        page, _ = free(lambda hand: hand.page.pilot.hear('cancel', {}))
        self.assertEqual(fly(page)['stage'], 'ready')
        self.assertNotIn('flying', page.stages)

    def test_a_closed_terminal(self):
        page, _ = free(lambda hand: (hand.page.typed.append(None), hand.lift()))
        self.assertEqual(fly(page)['stage'], 'blocked')
        self.assertNotIn('flying', page.stages)

    def test_strange_or_small_drags(self):
        for height in (0.05, -1, None, 'up', True, float('nan'), float('inf') * 0, [1]):
            with self.subTest(height=height):
                page, _ = free(lambda hand, height=height: hand.lift(height))
                self.grounded(page, fly(page), 'within 10 seconds')

    def test_a_wrong_word(self):
        page, _ = free(go='yes')
        self.assertNotIn('armed', (fly(page), page.stages)[1])
        self.assertNotIn('flying', page.stages)

    def test_go_in_terminal_still_needs_the_drag(self):
        page = Page(go=None)
        Hand(page)
        show = page.pilot.show

        def noted(**news):
            show(**news)
            if news.get('stage') == 'asking':
                page.typed.append('go\n')
        page.pilot.show = noted
        self.assertEqual(fly(page)['stage'], 'over')
        self.assertIn('armed', page.stages)

    def test_it_checks_again_at_the_drag(self):
        def page_gone(hand):
            hand.page.alive = False
            hand.page.pilot.drawn_at = -1e9
            hand.lift()
        page, _ = free(page_gone)
        info = fly(page)
        self.assertEqual(info['stage'], 'blocked')
        self.assertIn('this page', json.dumps(info['checks']))
        self.assertNotIn('flying', page.stages)

    def test_the_other_flights_need_no_drag(self):
        page = Page()
        page.fly('hover')
        self.assertNotIn('armed', page.stages)


class InTheAirTests(unittest.TestCase):
    def test_up_down_and_sideways_stay_in_the_box(self):
        for kind in (Page, RealPage):
            with self.subTest(kind=kind.__name__), switched_on():
                page, hand = free(kind=kind)
                corners = [(x, y, z) for x in (-9, 9) for y in (-9, 9) for z in (0.12, 9)]
                for n, (x, y, z) in enumerate(corners):
                    page.at(4 + 6 * n, lambda x=x, y=y, z=z: (
                        hand.steer(drag=[x, y]), hand.drag_to(z)))
                info = fly(page)
                self.assertEqual(info['result']['title'], 'Time was up. It landed')
                box = info['plan']['box']
                flown = [f for f in page.frames if f['stage'] == 'flying']
                steady = [f for f in flown if f['t'] > 4]
                for axis, (low, high) in enumerate(box):
                    targets = [f['g'][axis] for f in steady]
                    self.assertGreaterEqual(min(targets), low - 0.001)
                    self.assertLessEqual(max(targets), high + 0.001)
                    if axis:                 # the far end of x takes longer than 6 s to reach
                        self.assertAlmostEqual(min(targets), low, delta=0.02)
                        self.assertAlmostEqual(max(targets), high, delta=0.02)
                    self.assertLess(max(abs(f['p'][axis] - f['g'][axis]) for f in steady), 0.15)

    def test_a_quick_pretend_drone_keeps_up(self):
        """The faster limits. It has to stay well inside the 0.30 m where a flight gives up."""
        page, hand = free(quick=True)
        chance = random.Random(8)
        for n in range(48):
            x, y, z = chance.uniform(-2, 2), chance.uniform(-2, 2), chance.uniform(0.25, 2)
            page.at(3 + n, lambda x=x, y=y, z=z: (hand.steer(drag=[x, y]), hand.drag_to(z)))
        info = fly(page)
        self.assertEqual(info['result']['title'], 'Time was up. It landed')
        flown = [f for f in page.frames if f['stage'] == 'flying']
        most = max(math.dist(f['p'], f['g']) for f in flown if f['t'] > 3)
        self.assertLess(most, 0.25)
        fastest = max(math.dist(a['p'], b['p']) / (b['t'] - a['t'])
                      for a, b in zip(flown, flown[1:]) if b['t'] > a['t'])
        self.assertGreater(fastest, 3 * load().get('drone_app.steer_speed_m_s'))
        self.assertLess(max(f['p'][2] for f in flown), 1.15)

    def test_a_real_drone_is_never_quick(self):
        with self.assertRaises(SettingWrong):
            setups.build(setup_for('free'), real=True, quick=True)
        used = setups.build(setup_for('free'), real=True).settings
        usual = two_marks.choose_settings(False, setup_for('free')['drone'])
        for name in ('drone_app.steer_speed_m_s', 'drone_app.free_height_m', 'paths.speed_up_m_s2',
                     'flight.climb_speed_m_s', 'flight.land_speed_m_s'):
            self.assertEqual(used.get(name), usual.get(name), name)
        pilot = Pilot(None, None, radio=RealPage().radio, quick=True)       # even when asked for
        self.assertFalse(pilot.quick)

    def test_letting_go_stops_it(self):
        page, hand = free()
        page.at(4, lambda: hand.drag_to(0.6))
        page.at(4.5, lambda: hand.steer(height=None))
        fly(page)
        at = {round(f['t'], 1): f['g'][2] for f in page.frames if f['stage'] == 'flying'}
        self.assertLess(at[6.0], 0.58)
        self.assertEqual(at[6.0], at[20.0])

    def test_dragged_down_it_lands(self):
        for kind in (Page, RealPage):
            with self.subTest(kind=kind.__name__), switched_on():
                page, hand = free(kind=kind)
                page.at(6, lambda: [hand.drag_to(z) for z in (0.3, 0.2, 0.09, 0.02, 0.0)])
                info = fly(page)
                self.assertEqual(info['result']['title'], 'You landed it')
                self.assertEqual(info['presses'], 0)
                self.assertTrue(page.drone.landed_softly and page.drone.locked)
                self.assertLess(page.frames[-1]['t'], 12)

    def test_the_height_slider_never_lands_it(self):
        page, hand = free()
        page.at(5, lambda: hand.steer(height=0.0))
        self.assertEqual(fly(page)['result']['title'], 'Time was up. It landed')

    def test_the_first_press_after_a_drag_down_still_counts_as_one(self):
        """Dragging down is not a press, so ENTER works just as it always does."""
        page, hand = free()
        page.at(5, lambda: hand.drag_to(0.0))
        page.at(5.1, page.press)
        info = fly(page)
        self.assertEqual(info['presses'], 1)
        self.assertNotIn('Motors cut', info['result']['title'])

    def test_presses_land_and_cut(self):
        page, _ = free()
        page.at(5, page.press)
        self.assertEqual(fly(page)['result']['title'], 'Landed early')
        page, _ = free()
        page.at(5, page.press)
        page.at(5.2, page.press)
        self.assertIn('Motors cut', fly(page)['result']['title'])

    def test_a_closed_page_lands_while_dragging(self):
        page, hand = free()
        page.at(5, lambda: (hand.drag_to(0.6), setattr(page, 'alive', False)))
        fly(page)
        self.assertEqual(page.flight.stopped_early.split('. Press')[0], PAGE_GONE)
        self.assertTrue(page.drone.landed_softly)


class RealTests(unittest.TestCase):
    def test_switched_off_it_never_asks(self):
        page, _ = free(kind=RealPage)
        self.assertEqual(fly(page)['stage'], 'blocked')
        self.assertEqual(page.drone.modes, [])
        self.assertNotIn('armed', page.stages)

    def test_only_free_flight_can_be_steered(self):
        with switched_on():
            for flight, can in (('hover', False), ('trip', False), ('free', True)):
                page, hand = free(kind=RealPage)
                page.at(4, lambda hand=hand: hand.steer(drag=[0.2, 0.2], height=0.5))
                self.assertIs(page.fly(flight)['can_steer'], can)
                self.assertIs(page.pilot.plan.steered, can)

    def test_the_log_says_practice(self):
        with switched_on():
            self.assertEqual(setups.build(setup_for('free'), True).label, 'Practice-free')
        self.assertEqual(setups.build(setup_for('free')).label, 'SIM-free')


if __name__ == '__main__':
    unittest.main()
