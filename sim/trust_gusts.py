"""Pretend gusts for the trust model: makes them, and flies them.

Each gust gets its own wind, length, distance, delay and drone, picked at random from the ranges
in sim/trust_ranges.toml. Then several followers fly in that same gust, hear the same warning, and
differ in one thing only: how much they trust it.

Trust is a number from 0 to MOST_TRUST. It is multiplied with the strength in the warning, and
then the real code in control/warning_response.py does the rest. So 0 ignores the warning, and no
trust can get past that code's 5 degree limit.

Simulation only. The flight code never uses this.
"""

import math
import os
import random
import tomllib
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import numpy as np

from analysis.measures import average_over_time
from control.follower import FollowerController
from control.pid import PidCopy, push_from_lean
from shared.coordinates import follower_spot, scout_spot
from shared.warning import DelayQueue
from sim.pretend_drones import PretendFollower, PretendScout, pid_stand_in
from sim.run_gust import sim_settings
from sim.wind import FanWall
from sim.world import Link, World
from warning.arrival import estimate

RANGES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'trust_ranges.toml')
MOST_TRUST = 2.0
TRUST_STEPS = [0.25 * n for n in range(9)]     # every gust is flown with each of these
INPUTS = ('time_left_ms', 'strength_m_s', 'distance_m')
GUST_AT_S = 2.0          # the flaps start to open. The drones settle before that


def load_ranges(file=RANGES_FILE):
    with open(file, 'rb') as f:
        return tomllib.load(f)


def still_guessed(ranges):
    """The ranges nobody has measured yet. While there are any, every answer is a placeholder."""
    return [name for name, r in ranges.items() if r['source'] == 'GUESS']


def random_gust(ranges, seed):
    """One made-up gust. The same seed always gives the same gust."""
    dice = random.Random(seed)
    return {'seed': seed, 'gust_type': 'G-med'} | {
        name: dice.uniform(r['low'], r['high']) for name, r in ranges.items()}


def plan_gust(ranges, seed, gust_type, delay_ms, spacing_m=1.50):
    """One of the plan's own gusts. Only how the wind and the drone behave is random."""
    return random_gust(ranges, seed) | {
        'gust_type': gust_type, 'added_delay_ms': delay_ms, 'spacing_m': spacing_m,
        'gust_open_ms': sim_settings().get('gusts.%s.open_ms' % gust_type)}


def settings_for(gust, ranges):
    changes = {r['sets']: gust[name] for name, r in ranges.items() if 'sets' in r}
    del changes['gusts.G-med.open_ms']
    scout = sim_settings().get('positions.scout_from_flaps_m')
    return sim_settings(changes | {
        'run.test': 'T2', 'run.gust_type': gust['gust_type'], 'run.random_seed': gust['seed'],
        'gusts.%s.open_ms' % gust['gust_type']: gust['gust_open_ms'],
        'positions.follower_from_flaps_main_m': scout + gust['spacing_m'],
        'sim.front_speed_m_s': gust['front_speed_share'] * gust['wind_at_flaps_m_s'],
        'sim.lean_strength': 0.0})     # our real warning response instead of the stand-in


class Remembered:
    """The same settings, but each one is looked up only once. Makes the flights twice as fast."""

    def __init__(self, settings):
        self._settings, self._known = settings, {}

    def get(self, name):
        if name not in self._known:
            self._known[name] = self._settings.get(name)
        return self._known[name]

    def __getattr__(self, name):
        return getattr(self._settings, name)


class OwnDice:
    """The same world with separate dice, so every follower gets exactly the same noise."""

    def __init__(self, world, seed):
        self._world, self.random = world, random.Random(seed)

    def __getattr__(self, name):
        return getattr(self._world, name)


class TrustingFollower:
    """Flies the drone's standard PID plus the real warning response, like test T2.

    policy(inputs) gets what the follower knows when the warning comes out of the delay queue,
    in the order of INPUTS, and returns the trust. It is asked once per gust.
    """

    def __init__(self, settings, policy):
        self.settings, self.policy = settings, policy
        self.controller = FollowerController(settings)
        self.pid = [PidCopy(settings), PidCopy(settings)]
        self.heard = []
        self.inputs, self.trust, self.most_lean = None, 0.0, 0.0

    def hear(self, drone, warning):
        now, x = drone.world.now_us / 1000, drone.seen[0]
        arrival = estimate(self.settings, warning, x, now)
        if not warning.is_update and arrival.brace:
            self.inputs = (arrival.left_ms, warning.strength_m_s, x - warning.x_m)
            self.trust = min(MOST_TRUST, max(0.0, float(self.policy(self.inputs))))
        # As in flight/gust_session.py: a first message that comes after the gust gets no lean,
        # but the second one, with the gust's length, may come late
        self.controller.on_warning(
            replace(warning, strength_m_s=warning.strength_m_s * self.trust),
            arrival.time_ms if arrival.brace else None)

    def __call__(self, drone, spot, spot_speed):
        while self.heard:
            self.hear(drone, self.heard.pop(0))
        goal = self.controller.command(spot, spot_speed, drone.world.now_us / 1000)
        self.most_lean = max(self.most_lean, abs(self.controller.extra_lean[0]))
        return [push_from_lean(pid.lean_deg(goal[i], drone.seen[i], drone.speed[i]))
                for i, pid in enumerate(self.pid)] + [pid_stand_in(drone, spot, spot_speed)[2]]


def fly(gust, ranges, policies, moves=False):
    """Fly one gust with one follower for each policy. All of them are in the same gust.

    The drones hover, unless moves is True. On the simulator's simple paths the follower is
    already 4 to 6 cm off in calm air, which hides most of what a gust does.

    Returns the average distance from the commanded spot over the plan's 4 s window, in cm, for
    each policy, and what the followers knew when the warning came. That is None if no warning
    came, or if it came after the gust.
    """
    settings = Remembered(settings_for(gust, ranges))
    get = settings.get
    world = World(settings, gust['seed'])
    wall = FanWall(world)
    off = get('gusts.%s.rows_off' % gust['gust_type'])
    for row, column in wall.percent:
        wall.percent[row, column] = 0 if row in off else get('run.fan_percent')
    # Start at a random moment of the path
    start_us = world.now_us = round(1e6 * random.Random(gust['seed']).uniform(0, 60))

    pilots = [TrustingFollower(settings, policy) for policy in policies]
    followers = [PretendFollower(
        OwnDice(world, gust['seed']), wall, 'follower', follower_spot(settings), moves, pilot,
        queue=DelayQueue(gust['added_delay_ms']),
        on_release=lambda warning, _, pilot=pilot: pilot.heard.append(warning))
        for pilot in pilots]

    def arrives(data):
        for follower in followers:
            follower.receive_warning(data)
    last = Link(world, 'radio', arrives).send          # scout, computer, follower
    scout = PretendScout(world, wall, 'scout', scout_spot(settings), moves,
                         pid_stand_in, estimator=steady_estimate,
                         send_warning=Link(world, 'radio', last).send)
    for drone in [scout, *followers]:                  # clock errors are tested in sim.run_gust
        now = drone.clock.now_us()
        drone.position = list(drone._spot(world.now_us))
        drone.match.add([(world.now_us, now, world.now_us)])

    zero = start_us / 1e6 + GUST_AT_S + get('sim.flap_opening_ms') / 1000
    world.after(GUST_AT_S * 1e6, lambda: wall.move_flaps(1))
    world.after(GUST_AT_S * 1e6 + gust['gust_open_ms'] * 1000, lambda: wall.move_flaps(0))
    times, errors = [], []

    def note():
        times.append(world.now_us / 1e6 - zero)
        errors.append([math.dist(f.position[:2], f.spot[:2]) for f in followers])
    world.every(10_000, note)
    window = get('analysis.window_s')
    world.run_for((GUST_AT_S + get('sim.flap_opening_ms') / 1000 + window + 0.02) * 1e6)
    times, errors = np.array(times), np.array(errors)
    return {'error_cm': [100 * average_over_time(times, column, 0.0, window)
                         for column in errors.T],
            'inputs': pilots[0].inputs, 'trust': [pilot.trust for pilot in pilots],
            'most_lean_deg': [pilot.most_lean for pilot in pilots]}


def steady_estimate(drone):
    """The scout's wind estimate: the true wind plus noise, averaged over the last readings."""
    get = drone.world.settings.get
    last = drone.__dict__.setdefault('last_winds', [])
    last.append(drone.wind + drone.world.random.gauss(0, get('sim.wind_estimate_noise_m_s')))
    del last[:-get('estimator.average_readings')]
    return max(0.0, sum(last) / len(last))


def _fly_one(job):
    return fly(*job)


def fly_all(gusts, ranges, policies, moves=False):
    """Fly many gusts, several at a time."""
    with ProcessPoolExecutor() as workers:
        return list(workers.map(_fly_one, [(g, ranges, policies, moves) for g in gusts], chunksize=4))


class Always:
    """The same trust for every warning. This is the plan's fixed trust gain."""

    def __init__(self, trust):
        self.trust = trust

    def __call__(self, inputs):
        return self.trust
