"""Tests for flight/, with pretend drones and pretend time. No radio is opened."""

import argparse
import contextlib
import io
import math
import os
import signal
import tempfile
import time
import unittest
from unittest import mock

from flight import fly_path, radio_drone
from flight.flight import ERRORS_BEFORE_SILENCE, Flight, run
from flight.paths import make_plans
from flight.pretend import PretendDrone, PretendTime
from flight.room_check import room_problems
from flight.safety import app_silent
from shared.coordinates import follower_spot, scout_spot
from shared.gust_log import read
from shared.settings import SettingUnknown, SettingWrong, load
from sim.run_gust import sim_settings
from warning import packets

PATHS = ('line', 'circle', 'ellipse', 'helix', 'across')


def spots(settings, roles=('scout', 'follower')):
    both = {'scout': scout_spot(settings), 'follower': follower_spot(settings)}
    return {role: both[role] for role in roles}


class Air:
    """A flight with pretend drones, and a list of things to break and when."""

    def __init__(self, changes=None, roles=('scout', 'follower'), laps=2, **more):
        self.settings = sim_settings(changes)
        self.world = PretendTime()
        plans = make_plans(self.settings, spots(self.settings, roles), laps)
        self.drones = {role: PretendDrone(self.world, role, plan.floor_spot)
                       for role, plan in plans.items()}
        self.said, self.typed, self.later = [], [], []
        self.flight = Flight(self.settings, self.drones, plans, self.world.now_us,
                             self.said.append, self.keys, **more)

    @property
    def scout(self):
        return self.drones['scout']

    @property
    def follower(self):
        return self.drones['follower']

    def keys(self):
        typed, self.typed = self.typed, []
        return typed

    def sleep(self, seconds):
        for item in list(self.later):
            if self.flight.flying and self.flight.seconds() >= item[0]:
                self.later.remove(item)
                item[1]()
        self.world.sleep(seconds)

    def at(self, seconds, action):
        self.later.append((seconds, action))

    def set_at(self, seconds, thing, **values):
        self.at(seconds, lambda: [setattr(thing, k, v) for k, v in values.items()])

    def listen(self, seconds=6):
        end = self.world.now_us() + seconds * 1e6
        run(self.flight, lambda: self.world.now_us() >= end, self.sleep)
        return self.flight.problems_before_takeoff(5_000_000)

    def fly(self):
        problems = self.listen()
        assert not problems, problems
        self.flight.take_off()
        limit = self.world.now_us() + 400e6
        run(self.flight, lambda: self.flight.over or self.world.now_us() > limit, self.sleep)
        assert self.flight.over, 'the flight never ended'
        return self.flight

    def events(self, name):
        return [e for e in self.flight.events if e['event'] == name]


class PathTests(unittest.TestCase):
    def test_every_path_fits_and_flies(self):
        for path in PATHS:
            with self.subTest(path):
                air = Air({'run.path': path})
                plans = {r: d.plan for r, d in air.flight.drones.items()}
                self.assertEqual(room_problems(air.settings, plans), [])
                flight = air.fly()
                self.assertIsNone(flight.stopped_early)
                for role, drone in air.drones.items():
                    self.assertTrue(drone.landed_softly)
                    self.assertIsNone(drone.dropped_from)
                    self.assertTrue(drone.locked, 'motors must be locked at the end')
                    # Well inside the 0.15 m a gust test needs
                    self.assertLess(flight.drones[role].farthest_m, 0.12)
                self.assertEqual(len(air.events('path_start')), 2)
                self.assertEqual(len(air.events('path_end')), 2)

    def test_the_line_across_the_wind_keeps_its_distance_from_the_fans(self):
        settings = sim_settings({'run.path': 'across', 'paths.across_length_m': 0.4,
                                 'run.scout_moves': False})
        plans = make_plans(settings, spots(settings), 2)
        plan, center = plans['follower'], follower_spot(settings)
        seen = [plan.spot(plan.path_start_s + n / 50)
                for n in range(int(plan.path.time_for(2) * 50))]
        self.assertEqual({(x, z) for x, _, z in seen}, {(center[0], center[2])})
        sideways = [y - center[1] for _, y, _ in seen]
        self.assertAlmostEqual(sideways[0], 0.2)           # it starts at the cooler's end
        self.assertAlmostEqual(min(sideways), -0.2, delta=0.001)
        self.assertEqual(plans['scout'].spot(plan.path_start_s + 1), scout_spot(settings))

    def test_a_real_flight_waits_for_the_src(self):
        args = argparse.Namespace(pretend=False, phase0=None, path='across', spacing=None,
                                  scout_battery=None, follower_battery=None)
        with self.assertRaisesRegex(SettingWrong, 'SRC has not allowed yet: across'):
            fly_path.choose_settings(args)
        args.pretend = True
        fly_path.choose_settings(args)
        args.pretend, args.path = False, 'line'
        fly_path.choose_settings(args)

    def test_near_spacing_flies(self):
        air = Air({'run.spacing': 'near', 'run.path': 'line'})
        self.assertIsNone(air.fly().stopped_early)

    def test_one_drone(self):
        for role in ('scout', 'follower'):
            air = Air(roles=(role,), laps=1)
            self.assertIsNone(air.fly().stopped_early)
            self.assertTrue(air.drones[role].landed_softly)

    def test_scout_is_lower_and_a_spacing_ahead(self):
        for spacing, meters in (('main', 1.5), ('near', 0.75)):
            settings = sim_settings({'run.spacing': spacing})
            plans = make_plans(settings, spots(settings), 1)
            for t in (plans['scout'].path_start_s, plans['scout'].path_start_s + 1.3):
                a, b = plans['scout'].spot(t), plans['follower'].spot(t)
                self.assertAlmostEqual(b[0] - a[0], meters)
                self.assertAlmostEqual(b[2] - a[2], 0.3)

    def test_sizes_and_speed_come_from_settings(self):
        settings = sim_settings({'run.path': 'circle', 'paths.circle_width_m': 0.4,
                                 'paths.speed_m_s': 0.2})
        plan = make_plans(settings, spots(settings), 3)['follower']
        times = [plan.path_start_s + n / 50 for n in range(int(plan.path.time_for(3) * 50))]
        xs = [plan.spot(t)[0] for t in times]
        self.assertAlmostEqual(max(xs) - min(xs), 0.4, places=2)
        self.assertLess(max(math.hypot(*plan.speed(t)) for t in times), 0.202)

    def test_never_jumps(self):
        for path in PATHS:
            settings = sim_settings({'run.path': path})
            plan = make_plans(settings, spots(settings), 2)['follower']
            here = [plan.spot(n / 100) for n in range(int(plan.end_s * 100) + 50)]
            self.assertLess(max(math.dist(a, b) for a, b in zip(here, here[1:])), 0.0035)

    def test_finish_stops_at_the_end_of_the_lap(self):
        air = Air({'run.path': 'circle'}, laps=None)
        air.at(20, air.flight.finish)
        self.assertIsNone(air.fly().stopped_early)
        self.assertLess(air.flight.seconds(), 35)


class MotionTests(unittest.TestCase):
    """The extra motion that motion=settings turns on."""

    def drone(self, mode, aim, height=1.0, **changes):
        settings = sim_settings({k.replace('__', '.'): v for k, v in changes.items()})
        self.time = PretendTime()
        drone = PretendDrone(self.time, 'one', (0.0, 0.0, height), motion=settings)
        drone.landing = None
        drone.fly(mode, aim, 2)
        return drone

    def test_leaning_takes_a_moment(self):
        drone = self.drone('position', (1.0, 0.0, 1.0), sim__lean_lag_ms=100)
        self.time.sleep(0.02)
        self.assertEqual(drone.wanted_tilt[0], 20)
        self.assertLess(drone.tilt[0], 10)
        self.assertGreater(drone.tilt[0], 1)

    def test_it_slides_when_it_only_stays_level(self):
        for degrees, least, most in ((0.0, 0.0, 0.001), (2.0, 0.02, 0.10)):
            drone = self.drone('level', 1.0, sim__level_error_deg=degrees)
            self.time.sleep(0.48)
            slid = math.hypot(*drone.position[:2])
            self.assertTrue(least <= slid <= most, slid)

    def test_it_falls_like_a_thrown_thing(self):
        drone = self.drone('position', (0.0, 0.0, 1.0), sim__wind_push_per_s=0.0)
        drone.speed = [0.3, 0.0, 0.0]
        drone.flip()
        began = self.time.now_us()
        while drone.position[2] > 0:
            self.time.sleep(0.01)
        # From 1 m, a fall takes the square root of 2 / 9.81, so 0.45 s.
        self.assertAlmostEqual((self.time.now_us() - began) / 1e6, 0.45, delta=0.03)
        self.assertAlmostEqual(drone.position[0], 0.3 * 0.45, delta=0.02)


class RoomTests(unittest.TestCase):
    def problems(self, **changes):
        settings = sim_settings({k.replace('__', '.'): v for k, v in changes.items()})
        return ' '.join(room_problems(settings, make_plans(settings, spots(settings), 1)))

    def test_refuses_what_does_not_fit(self):
        for changes, words in (
                ({'positions__scout_from_flaps_m': 0.4}, 'to the flaps'),
                ({'flight_area__from_flaps_end_m': 2.6}, 'downwind end'),
                ({'flight_area__desk_side_y_m': -0.3}, 'desk side'),
                ({'flight_area__cooler_side_y_m': 0.3}, 'cooler side'),
                ({'room__ceiling_m': 1.5}, 'ceiling'),
                ({'positions__scout_height_m': 0.4}, 'above the floor'),
                ({'base_stations__range_m': 2.0}, 'range of base station'),
                ({'base_stations__station_1_height_m': 1.5}, 'below base station 1'),
                ({'run__spacing': 'near', 'run__scout_moves': False}, 'between the drones')):
            with self.subTest(words):
                self.assertIn(words, self.problems(**changes))

    def test_an_unmeasured_room_stops_it(self):
        settings = load()
        with self.assertRaises(SettingUnknown):
            room_problems(settings, make_plans(settings, spots(settings), 1))


class AbortTests(unittest.TestCase):
    """Every rule that ends a flight early. The other drone always lands gently."""

    def check(self, air, words, follower='lands', scout='lands'):
        flight = air.fly()
        self.assertIn(words, flight.stopped_early)
        for drone, how in ((air.follower, follower), (air.scout, scout)):
            if how == 'lands':
                self.assertIsNone(drone.dropped_from, 'it dropped')
                self.assertTrue(drone.landed_softly)
                self.assertNotIn('level', drone.modes)
            elif how == 'level':
                self.assertIsNone(drone.dropped_from, 'it dropped')
                self.assertIn('level', drone.modes)
            else:
                self.assertIsNotNone(drone.dropped_from, 'its motors should have stopped')
        return flight

    def test_too_far_from_its_spot(self):
        air = Air()
        air.set_at(8, air.follower, push=[0.0, 4.5, 0.0])
        air.set_at(9.0, air.follower, push=[0.0, 0.0, 0.0])
        flight = self.check(air, 'from its spot')
        self.assertGreater(flight.drones['follower'].farthest_m, 0.3)
        self.assertTrue(any('PROBLEM' in line for line in air.said))

    def test_a_small_push_does_not_land_it(self):
        air = Air()
        air.set_at(8, air.follower, push=[0.0, 2.0, 0.0])
        air.set_at(8.2, air.follower, push=[0.0, 0.0, 0.0])
        self.assertIsNone(air.fly().stopped_early)

    def test_landing_not_working_cuts_it(self):
        air = Air()
        air.set_at(8, air.follower, push=[0.0, 40.0, 0.0])
        self.check(air, 'follower', follower='cut')

    def test_going_up_cuts_it(self):
        air = Air()
        air.set_at(8, air.follower, push=[0.0, 0.0, 14.0])
        self.check(air, 'follower', follower='cut')
        self.assertIn('kept going up', [e['detail'] for e in air.events('problem')])

    def test_no_readings_for_a_second(self):
        air = Air()
        air.set_at(8, air.follower, silent=True)
        self.check(air, 'stopped sending readings')
        lost = air.events('problem')[0]['arrival_time_shared_us'] / 1e6
        self.assertAlmostEqual(lost - air.flight.took_off_us / 1e6, 9.0, delta=0.15)

    def test_a_short_gap_does_not_land_it(self):
        air = Air()
        air.set_at(8, air.follower, silent=True)
        air.set_at(8.6, air.follower, silent=False)
        self.assertIsNone(air.fly().stopped_early)

    def test_radio_gone_both_ways(self):
        # It can't hear us, so our app on the drone lands it after 1 s.
        air = Air()
        air.set_at(8, air.follower, radio=False)
        self.check(air, 'follower')
        self.assertEqual(air.follower.landing.doing, packets.LOCKED)

    def test_a_stuck_radio_does_not_starve_the_other_drone(self):
        air = Air()
        air.set_at(8, air.scout, radio=False, stuck_us=60_000)
        heard, fly_to = [], air.follower.fly_to
        air.follower.fly_to = lambda spot: (heard.append(air.flight.seconds()), fly_to(spot))[1]
        self.check(air, 'scout')
        self.assertGreater(len([t for t in heard if 8 < t < 9]), 25)

    def test_link_closed(self):
        air = Air()
        air.set_at(8, air.scout, link_open=False)
        self.check(air, 'lost its radio link')
        self.assertTrue(any('LOST CONTACT' in line for line in air.said))

    def test_broken_sideways_position(self):
        air = Air()
        air.set_at(8, air.follower, broken=('x_m', 'y_m'))
        self.check(air, 'sideways position', follower='level')

    def test_broken_height_or_tilt(self):
        for name in ('z_m', 'roll_deg', 'pitch_deg'):
            air = Air()
            air.set_at(8, air.follower, broken=(name,))
            self.check(air, 'height or tilt', follower='cut')

    def test_position_breaks_while_landing(self):
        air = Air()
        air.at(8, lambda: air.typed.append('\n'))
        air.set_at(9, air.follower, broken=('x_m',))
        self.check(air, 'ENTER', follower='level')

    def test_lighthouse_gone(self):
        air = Air()
        air.set_at(8, air.follower, blind=True)
        self.check(air, 'Lighthouse', follower='level')
        self.assertEqual(len(air.events('tracking_lost')), 1)

    def test_short_lighthouse_gap_is_logged_but_flies_on(self):
        air = Air()
        air.set_at(8, air.follower, blind=True)
        air.set_at(8.2, air.follower, blind=False)
        self.assertIsNone(air.fly().stopped_early)
        self.assertEqual([len(air.events(n)) for n in ('tracking_lost', 'tracking_back')], [1, 1])

    def test_low_battery(self):
        air = Air()
        air.set_at(8, air.scout, battery_v=3.5)
        self.check(air, 'low battery')

    def test_a_short_battery_dip_does_not_land_it(self):
        air = Air()
        air.set_at(8, air.scout, battery_v=3.5)
        air.set_at(8.5, air.scout, battery_v=4.0)
        self.assertIsNone(air.fly().stopped_early)

    def test_flipped(self):
        air = Air()
        air.at(8, air.follower.flip)
        self.check(air, 'flipped', follower='cut')

    def test_enter_lands_both(self):
        air = Air()
        air.at(8, lambda: air.typed.append('\n'))
        self.check(air, 'ENTER')

    def test_enter_twice_cuts_both_however_far_apart(self):
        for gap in (0, 0.05, 0.3, 1, 2):
            with self.subTest(gap=gap):
                air = Air()
                air.at(8, lambda: air.typed.append('\n'))
                air.at(8 + gap, lambda: air.typed.append('\n'))
                self.check(air, 'MOTORS CUT', follower='cut', scout='cut')

    def test_enter_after_a_landing_that_began_by_itself(self):
        air = Air()
        air.at(8, lambda: air.flight.land('a pretend problem'))
        air.at(8.3, lambda: air.typed.append('\n'))
        self.check(air, 'a pretend problem')
        air = Air()
        air.at(8, lambda: air.flight.land('a pretend problem'))
        air.at(8.3, lambda: air.typed.append('\n'))
        air.at(8.9, lambda: air.typed.append('\n'))
        self.check(air, 'MOTORS CUT', follower='cut', scout='cut')

    def test_words_before_enter_change_nothing(self):
        air = Air()
        air.at(8, lambda: air.typed.append('x\n'))
        self.check(air, 'ENTER')

    def test_closed_keyboard_is_not_a_second_enter(self):
        air = Air()
        air.at(8, lambda: air.typed.append('\n'))
        air.at(8.5, lambda: air.typed.extend(['half a line', None]))
        self.check(air, 'ENTER')

    def test_keyboard_gone(self):
        air = Air()
        air.at(8, lambda: air.typed.append(None))
        self.check(air, 'keyboard')

    def test_enter_before_they_leave_the_floor(self):
        air = Air()
        air.at(-1, lambda: air.typed.append('\n'))
        air.fly()
        self.assertEqual((air.scout.highest, air.follower.highest), (0.0, 0.0))

    def test_too_long(self):
        air = Air({'flight.max_flight_s': 10}, laps=None)
        self.check(air, 'longest allowed')

    def test_computer_stuck_for_a_moment(self):
        air = Air()
        air.at(8, lambda: air.world.sleep(0.45))
        self.check(air, 'the computer got stuck')

    def test_computer_frozen(self):
        """If the computer freezes, each drone stays on its spot, then lands by itself."""
        air = Air()
        air.listen()
        air.flight.take_off()
        run(air.flight, lambda: air.flight.seconds() > 8, air.sleep)
        air.world.sleep(0.8)
        self.assertEqual([d.landing.doing for d in air.drones.values()], [packets.HOLDING] * 2)
        spots = [d.position[:2] for d in air.drones.values()]
        air.world.sleep(14)
        for drone, spot in zip(air.drones.values(), spots):
            self.assertIsNone(drone.dropped_from, 'it dropped')
            self.assertTrue(drone.landed_softly and drone.locked)
            self.assertNotIn('level', drone.modes)
            self.assertLess(math.dist(drone.position[:2], spot), 0.1)

    def test_controller_error_lands(self):
        def broken(*_):
            raise ZeroDivisionError('oops')
        air = Air(command=broken)
        self.check(air, 'another part of the program failed')

    def test_controller_asks_for_a_far_or_broken_spot(self):
        for spot in ((9.0, 0.0, 1.0), (math.nan, 0.0, 1.0)):
            air = Air(command=lambda *_, spot=spot: spot)
            self.check(air, 'too far away')

    def test_reading_hook_error_lands(self):
        air = Air()

        def hook(role, row):
            if air.flight.seconds() > 8:
                raise KeyError('oops')
        air.flight.on_reading = hook
        self.check(air, 'another part of the program failed')

    def test_our_own_error_once_lands(self):
        air = Air()
        state, times = air.flight.drones['scout'], []

        def once(seconds):
            if not times:
                times.append(1)
                raise RuntimeError('oops')
            return type(state.plan).on_path(state.plan, seconds)
        air.set_at(8, state.plan, on_path=once)
        self.check(air, 'program error')

    def break_our_program(self, air):
        air.at(8, lambda: setattr(air.flight, '_fly', mock.Mock(side_effect=RuntimeError('oops'))))

    def test_our_own_error_that_never_stops(self):
        # The program goes quiet and waits, so closing the radio can't drop a drone.
        air = Air()
        self.break_our_program(air)
        self.check(air, 'program error')
        self.assertTrue(all(d.locked for d in air.drones.values()))

    def test_enter_twice_still_cuts_when_our_program_is_broken(self):
        air = Air()
        self.break_our_program(air)
        air.at(8 + ERRORS_BEFORE_SILENCE / 50 + 0.5, lambda: air.typed.extend('\n\n'))
        self.check(air, 'MOTORS CUT', follower='cut', scout='cut')

    def test_broken_keyboard_and_program_still_ends(self):
        air = Air()
        self.break_our_program(air)
        air.at(8, lambda: setattr(air.flight, 'keys', mock.Mock(side_effect=OSError('gone'))))
        self.check(air, 'program error')

    def test_enter_twice_cuts_a_drone_that_is_landing_by_itself(self):
        air = Air()
        air.at(8, lambda: air.world.sleep(1.3))
        air.at(9.8, lambda: air.typed.extend('\n\n'))
        self.check(air, 'MOTORS CUT', follower='cut', scout='cut')

    def test_computer_back_while_it_lands_by_itself(self):
        air = Air()
        air.at(8, lambda: air.world.sleep(1.6))
        self.check(air, 'the computer got stuck')

    def test_radio_back_while_it_lands_by_itself(self):
        # Its last message can be 0.2 s old already, so 0.7 s is the longest sure to be fine.
        for seconds in (0.7, 1.1, 2.0, 4.0):
            with self.subTest(seconds):
                air = Air()
                air.set_at(8, air.follower, radio=False)
                air.set_at(8 + seconds, air.follower, radio=True)
                self.check(air, '') if seconds > 1 else self.assertIsNone(air.fly().stopped_early)

    def test_lost_radio_and_a_broken_position(self):
        air = Air()
        air.set_at(8, air.follower, radio=False, broken=('x_m',))
        self.check(air, 'follower', follower='level')

    def test_does_not_fly_without_the_landing_app(self):
        def gone(drone):
            drone.landing = None

        def other_settings(drone):
            drone.landing.hear = lambda _: drone.answer(
                packets.LANDING_LAYOUT.pack(b'L', packets.WATCHING, 700, 300))

        def locked(drone):
            drone.landing.doing = packets.LOCKED
        for change, words in ((gone, 'no answer from our landing app'),
                              (other_settings, 'did not take our settings'),
                              (locked, 'already stopped it')):
            air = Air()
            change(air.follower)
            air.listen()
            found = air.flight.problems_before_takeoff(1e6)
            self.assertTrue(any(words in text for text in found), found)

    def stop_app(self, air, drone):
        """Its landing app does nothing any more, but its readings still arrive."""
        drone.landing = None
        self.stopped_s = air.flight.seconds()

    def test_app_that_stops_in_the_air_lands_every_drone(self):
        # Either drone, during the climb and on the path
        for role in ('scout', 'follower'):
            for when in (0.5, 8):
                with self.subTest(role=role, when=when):
                    air = Air()
                    air.at(when, lambda: self.stop_app(air, air.drones[role]))
                    self.check(air, role + ' has a landing app that stopped answering')
                    self.assertEqual(len(air.events('problem')), 1)
                    for event in air.events('landing'):
                        began = (event['sender_time_shared_us'] - air.flight.took_off_us) / 1e6
                        self.assertAlmostEqual(began - self.stopped_s, 1.1, delta=0.2)

    def test_a_drone_flying_alone_lands_too(self):
        air = Air(roles=('follower',))
        air.at(8, lambda: self.stop_app(air, air.follower))
        self.assertIn('stopped answering', air.fly().stopped_early)
        self.assertTrue(air.follower.landed_softly)
        self.assertIsNone(air.follower.dropped_from)

    def test_a_few_missing_answers_change_nothing(self):
        air = Air()
        answer = air.follower.answer
        air.set_at(8, air.follower, answer=lambda data: None)
        air.set_at(8.7, air.follower, answer=answer)
        self.assertIsNone(air.fly().stopped_early)
        self.assertEqual(air.events('problem'), [])

    def test_our_own_delay_is_not_blamed_on_the_app(self):
        air = Air()
        air.listen()
        state, now = air.flight.drones['follower'], air.world.now_us()
        state.app_us, state.asked_us = now - 5_000_000, None      # asked nothing for 5 seconds
        self.assertFalse(app_silent(state, now))
        state.asked_us = now - 900_000
        self.assertFalse(app_silent(state, now))
        state.asked_us = now - 1_100_000
        self.assertTrue(app_silent(state, now))
        air = Air()
        air.at(8, lambda: air.world.sleep(1.6))
        self.check(air, 'the computer got stuck')
        self.assertFalse(any('stopped answering' in line for line in air.said))

    def test_app_that_stops_during_the_landing_still_lands(self):
        air = Air()
        air.at(8, lambda: air.typed.append('\n'))
        air.at(8.2, lambda: self.stop_app(air, air.follower))
        self.check(air, 'ENTER')
        self.assertTrue(any('stopped answering' in line for line in air.said))

    def test_enter_twice_still_cuts_after_an_app_stops(self):
        air = Air()
        air.at(8, lambda: self.stop_app(air, air.follower))
        air.at(9.6, lambda: air.typed.extend(['\n', '\n']))
        self.check(air, 'MOTORS CUT', follower='cut', scout='cut')

    def test_app_that_stops_just_before_go_keeps_every_drone_down(self):
        air = Air()
        self.assertEqual(air.listen(), [])
        air.follower.landing = None
        state = air.flight.drones['follower']
        run(air.flight, lambda: air.world.now_us() - state.app_us > 950_000, air.sleep)
        self.assertEqual(air.flight.problems_before_takeoff(5_000_000), [])   # not noticed yet
        air.flight.take_off()
        run(air.flight, sleep=air.sleep)
        self.assertIn('stopped answering', air.flight.stopped_early)
        for drone in air.drones.values():
            self.assertEqual(drone.highest, 0.0)
            self.assertNotIn('position', drone.modes)
            self.assertTrue(drone.locked)

    def test_drone_clock_restart_does_not_end_the_program(self):
        air = Air()
        air.set_at(8, air.follower, clock_start_us=0)
        flight = air.fly()
        self.assertTrue(air.follower.landed_softly)
        self.assertTrue(air.events('clock_problem'))
        flight.take_rows()


class BeforeTakeoffTests(unittest.TestCase):
    def test_refuses(self):
        cases = [
            ({'battery_v': 4.05}, 'battery too low'), ({'broken': ('battery_v',)}, 'battery too low'),
            ({'deck': False}, 'no Lighthouse deck'), ({'blind': True}, 'tracking is not steady'),
            ({'silent': True}, 'not sending readings'), ({'link_open': False}, 'lost its radio link'),
            ({'position': [0.0, 0.0, 0.0]}, 'from its start spot'), ({'yaw': 90.0}, 'turned 90'),
            ({'broken': ('x_m',)}, 'from its start spot'), ({'locked': True}, 'locked'),
            ({'flipped': True}, 'tipped over'), ({'kp': 3.0}, 'posCtlPid'),
            ({'kp': None}, 'posCtlPid')]
        for values, words in cases:
            with self.subTest(words):
                air = Air()
                for name, value in values.items():
                    setattr(air.follower, name, value)
                self.assertIn(words, ' '.join(air.listen()))

    def test_refuses_when_readings_go_missing(self):
        air = Air()
        air.listen(3)
        air.follower.silent = True
        air.listen(1.5)
        air.follower.silent = False
        self.assertIn('readings arrived', ' '.join(air.listen(1)))

    def test_nothing_moves_before_go(self):
        air = Air()
        air.listen(20)
        for drone in air.drones.values():
            self.assertEqual((drone.modes, drone.heard_us), ([], None))


class Typed:
    """A person at the keyboard."""

    def __init__(self, *answers, early=()):
        self.answers, self.now = list(answers), list(early)

    def asked(self):
        self.now += self.answers

    def __call__(self):
        lines, self.now = self.now, []
        return lines


class ProgramTests(unittest.TestCase):
    def fly(self, keys):
        settings = sim_settings()
        plans = make_plans(settings, spots(settings), 1)
        links, now_us, sleep = fly_path.pretend_links(settings, plans)
        with contextlib.redirect_stdout(io.StringIO()):
            return links, fly_path.fly(settings, plans, links, now_us, sleep, keys)

    def test_only_go_starts_a_motor(self):
        for keys in (Typed('no\n'), Typed('\n'), Typed(None), Typed('go now\n'),
                     Typed('go\n', '\n'), Typed('', early=['go\n'])):
            links, flight = self.fly(keys)
            self.assertIsNone(flight)
            self.assertTrue(all(d.modes == [] for d in links.values()))
        links, flight = self.fly(Typed('go\n'))
        self.assertIsNone(flight.stopped_early)

    def press_in_the_air(self, *presses):
        """presses: (seconds after takeoff, 'C' for a real Ctrl+C signal, or 'ENTER')."""
        keys, waiting, real = Typed('go\n'), list(presses), fly_path.run

        def run_and_press(flight, until=None, sleep=None):
            def pressing_sleep(seconds):
                while waiting and flight.took_off_us is not None and (
                        flight.seconds() >= waiting[0][0]):
                    if waiting.pop(0)[1] == 'C':
                        signal.raise_signal(signal.SIGINT)
                    else:
                        keys.now.append('\n')
                sleep(seconds)
            real(flight, until, pressing_sleep)
        with mock.patch.object(fly_path, 'run', run_and_press):
            return self.fly(keys)

    def test_ctrl_c_once_lands(self):
        before = signal.getsignal(signal.SIGINT)
        links, flight = self.press_in_the_air((8, 'C'))
        self.assertIn('pressed Ctrl+C', flight.stopped_early)
        for link in links.values():
            self.assertTrue(link.landed_softly)
            self.assertIsNone(link.dropped_from)
        self.assertIs(signal.getsignal(signal.SIGINT), before)

    def test_a_second_press_cuts_whichever_keys(self):
        for keys in (('C', 'C'), ('C', 'ENTER'), ('ENTER', 'C')):
            for gap in (0, 1):
                with self.subTest(keys=keys, gap=gap):
                    links, flight = self.press_in_the_air((8, keys[0]), (8 + gap, keys[1]))
                    self.assertIn('MOTORS CUT', flight.stopped_early)
                    for link in links.values():
                        self.assertIsNotNone(link.dropped_from)

    def test_ctrl_c_before_takeoff_stops_the_program(self):
        class Interrupted(Typed):
            def asked(self):
                signal.raise_signal(signal.SIGINT)
        with self.assertRaises(KeyboardInterrupt):
            self.fly(Interrupted())

    def run_main(self, *words):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fly_path.main(list(words))
        return code, out.getvalue()

    def test_whole_pretend_flight_is_logged(self):
        with tempfile.TemporaryDirectory() as folder:
            code, text = self.run_main('--pretend', '--drones', 'both', '--laps', '1',
                                       '--out', folder)
            self.assertEqual(code, 0, text)
            name, = os.listdir(folder)
            self.assertRegex(name, r'^\d{4}-\d\d-\d\d_SIM-path_run01$')
            rows = read(os.path.join(folder, name), 'samples')
            self.assertEqual({r['drone'] for r in rows}, {'scout', 'follower'})
            self.assertTrue(all(r['sender_time_shared_us'] for r in rows))
            self.assertTrue(read(os.path.join(folder, name), 'clocks'))
            self.assertEqual(read(os.path.join(folder, name), 'gusts'), [])
            # The shared time is right to a few ms: pretend time is the truth here.
            follower = [r for r in rows if r['drone'] == 'follower']
            late = [float(r['arrival_time_shared_us']) - float(r['sender_time_shared_us'])
                    for r in follower]
            self.assertTrue(all(0 <= ms <= 8000 for ms in late), (min(late), max(late)))

    def test_real_flight_stops_before_the_radio(self):
        with mock.patch.object(radio_drone, 'start_radio') as radio:
            code, text = self.run_main()
            self.assertEqual(code, 1)
            self.assertIn('flight_area', text)
            code, text = self.run_main('--phase0', 'path')
            self.assertEqual(code, 1)
            self.assertIn('not approved', text)
            radio.assert_not_called()

    def test_too_many_laps(self):
        code, text = self.run_main('--pretend', '--laps', '100')
        self.assertEqual(code, 1)
        self.assertIn('longer than', text)

    def test_closed_keyboard_becomes_none(self):
        keys = fly_path.Keyboard(io.StringIO('go\n'))
        lines = []
        while None not in lines:
            lines += keys()
        self.assertEqual(lines, ['go\n', None])

    def test_two_quick_enters_both_arrive(self):
        read_end, write_end = os.pipe()
        with os.fdopen(read_end) as stream:
            keys, lines = fly_path.Keyboard(stream), []
            os.write(write_end, b'\n\n')
            deadline = time.monotonic() + 5
            while len(lines) < 2 and time.monotonic() < deadline:
                lines += keys()
            self.assertEqual(lines, ['\n', '\n'])       # while the keyboard is still open
            os.close(write_end)
            while None not in lines:
                lines += keys()


class RadioDroneTests(unittest.TestCase):
    """The real drone's messages, checked without a radio."""

    def test_readings_fit_in_one_message_each(self):
        size = {'float': 4, 'uint16_t': 2, 'int16_t': 2, 'FP16': 2}
        for variables in radio_drone.GROUPS.values():
            self.assertLessEqual(sum(size[kind] for _, kind in variables), 26)

    def drone(self):
        drone = radio_drone.RadioDrone('Drone 1', 'radio://none', lambda: 123)
        return drone

    def groups(self, stamp, **changes):
        values = {name: {v: 1.0 for v, _ in vs} for name, vs in radio_drone.GROUPS.items()}
        values['where'] |= {'stateEstimate.pitch': 3.0, 'pm.vbatMV': 4100, 'supervisor.info': 0}
        values['motion'] |= {'controller.pitch': 4.0, 'stateEstimateZ.vx': 250}
        return {name: (changes.get(name, stamp), data) for name, data in values.items()}

    def test_reading_units_and_signs(self):
        drone = self.drone()
        for name in ('motion', 'motors', 'where'):
            drone._group_came(name, *self.groups(5000)[name])
        arrived, reading = drone.readings.popleft()
        self.assertEqual((arrived, reading['sender_time_us']), (123, 5_000_000))
        self.assertEqual((reading['pitch_deg'], reading['command_pitch_deg']), (-3.0, -4.0))
        self.assertEqual((reading['battery_v'], reading['vx_m_s']), (4.1, 0.25))

    def test_same_names_as_the_pretend_drone(self):
        drone = self.drone()
        for name in ('motion', 'motors', 'where'):
            drone._group_came(name, *self.groups(5000)[name])
        pretend = PretendDrone(PretendTime(), 'p', (0, 0, 0))._reading()
        self.assertEqual(set(drone.readings[0][1]), set(pretend))

    def test_old_and_new_groups_are_not_mixed(self):
        drone = self.drone()
        groups = self.groups(5000, motors=4900)
        for name in ('motion', 'motors', 'where'):
            drone._group_came(name, *groups[name])
        self.assertFalse(drone.readings)

    def test_same_functions_as_the_pretend_drone(self):
        for name in ('facts', 'is_open', 'fly_to', 'come_down_level', 'stop_motors', 'cut',
                     'send_packet', 'ping'):
            self.assertTrue(callable(getattr(radio_drone.RadioDrone, name)))
            self.assertTrue(callable(getattr(PretendDrone, name)))

    def test_real_cflib_accepts_every_command(self):
        """Uses the real library with a pretend cable, so a wrong name or type shows up."""
        from cflib.crazyflie import Crazyflie
        cf, sent = Crazyflie(), []
        cf.send_packet = lambda packet, *_, **__: sent.append((packet.port, bytes(packet.data)))
        cf.link = mock.Mock()
        # The version the drone reports decides how some messages are packed.
        cf.platform = mock.Mock(get_protocol_version=lambda: 12)
        drone = self.drone()
        drone.scf = mock.Mock(cf=cf)
        with mock.patch.object(radio_drone, 'send', lambda scf, f, *v: (f(*v), True)[1]):
            drone.fly_to((1.0, 2.0, 0.5))
            drone.come_down_level(0.4)
            drone.stop_motors()
            drone.cut()
            drone.send_packet(b'x' * 29)
            drone.ping()
        self.assertEqual(len(sent), 6)
        self.assertTrue(all(len(data) <= 30 for _, data in sent))

    def test_ping_comes_back(self):
        drone, sent = self.drone(), []
        drone.scf = mock.Mock()
        with mock.patch.object(radio_drone, 'send', lambda scf, f, packet: sent.append(packet)):
            drone.ping()
        drone.now_us = lambda: 4123
        drone._echo_came_back(sent[0])
        self.assertEqual(list(drone.echoes), [4000])


if __name__ == '__main__':
    unittest.main()
