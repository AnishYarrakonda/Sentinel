"""The pretend fan wall and the gust it makes.

Fans push air against the flaps. When the flaps open, the wind at the flaps builds up,
then travels downwind at a steady speed. On the way it mixes with the still air around it,
so the smooth part in the middle gets narrower and the edges get wider and rougher.

The shape follows measurements of another fan array (arXiv 2309.00458): its middle kept
about the same speed out to 3 times the array's height, while the calm part there shrank to
about half the height. Those fans were smaller and had no flaps, so for our wall every
number here is still a guess. It can't predict a real gust.
"""

import math
import random

SWIRLS = 6          # how many waves of different speeds make up the roughness


class FanWall:
    def __init__(self, world):
        get = world.settings.get
        self.world = world
        self.rows, self.columns = get('fans.rows'), get('fans.columns')
        self.percent = {(r, c): 0 for r in range(1, self.rows + 1)
                        for c in range(1, self.columns + 1)}
        self.changed_us = 0         # when a fan speed last changed
        self.flap_changes = [(0, 0.0, 0.0)]   # (when, open from, open to). 0 shut, 1 open
        # Its own dice, so the roughness doesn't change anything else that is random.
        dice = random.Random(get('run.random_seed'))
        slow, fast = get('sim.swirl_slowest_hz'), get('sim.swirl_fastest_hz')
        self._swirls = [[(2 * math.pi * slow * (fast / slow) ** dice.random(),   # turns per second
                          dice.uniform(-6, 6), dice.uniform(-6, 6),              # turns per meter
                          dice.uniform(0, 2 * math.pi)) for _ in range(SWIRLS)]
                        for _axis in range(3)]

    def set_fan(self, row, column, percent):
        if self.percent[row, column] != percent:
            self.percent[row, column] = percent
            self.changed_us = self.world.now_us

    def move_flaps(self, target):
        """Start moving the flaps to 1 (open) or 0 (shut)."""
        now = self.world.now_us
        if self.flap_changes[-1][2] != target:
            self.flap_changes.append((now, self.flaps_open(now), target))

    def flaps_open(self, at_us):
        """How far open the flaps were at that time, from 0 to 1."""
        get = self.world.settings.get
        if get('sim.flaps_stuck'):
            return 0.0
        when, start, target = next((change for change in reversed(self.flap_changes)
                                    if change[0] <= at_us), self.flap_changes[0])
        # Air that left before the run began left shut flaps, so never less than 0.
        moved = max(0.0, (at_us - when) / (get('sim.flap_opening_ms') * 1000))
        return max(target, start - moved) if target < start else min(target, start + moved)

    def rpm(self):
        """Average fan speed, building up after a change."""
        get = self.world.settings.get
        share = min(1.0, (self.world.now_us - self.changed_us) / (get('sim.fan_settle_s') * 1e6))
        average = sum(self.percent.values()) / len(self.percent)
        return get('sim.fan_full_rpm') * average / 100 * share

    def settled(self):
        get = self.world.settings.get
        waited = self.world.now_us - self.changed_us
        return any(self.percent.values()) and waited >= get('sim.fan_settle_s') * 1e6

    def _share_of_full(self, from_flaps_m, y, z):
        """Share of the full wind here, from 0 to 1. Air from each fan spreads on its way."""
        get = self.world.settings.get
        size = get('fans.fan_size_m')
        blur = get('sim.row_blur_m') + get('sim.spread_per_m') * from_flaps_m

        def reaches(place, count, first_is_highest):
            """How much each row or column adds at this height or sideways place."""
            middle = (count + 1) / 2
            sign = 1 if first_is_highest else -1
            return [math.exp(-((place - sign * (middle - n) * size) / blur) ** 2)
                    for n in range(1, count + 1)]
        rows = reaches(z - get('fans.center_height_m'), self.rows, True)
        columns = reaches(y, self.columns, False)
        total = sum(percent * rows[row - 1] * columns[column - 1]
                    for (row, column), percent in self.percent.items() if percent)
        return total / get('sim.full_wind_at_percent') * (size / (blur * math.sqrt(math.pi))) ** 2

    def wind_vector(self, from_flaps_m, y, z):
        """The wind right now as (downwind, sideways, up), in m/s. y is from the middle."""
        get = self.world.settings.get
        if from_flaps_m < 0:
            return 0.0, 0.0, 0.0
        # The air here now left the flaps a while ago.
        left_us = self.world.now_us - 1e6 * from_flaps_m / get('sim.front_speed_m_s')
        # Average how open the flaps were over the rise time, so it builds gradually.
        steps = 5
        rise_us = get('sim.rise_ms') * 1000
        opened = sum(self.flaps_open(left_us - rise_us * i / steps) for i in range(steps)) / steps
        if opened == 0:
            return 0.0, 0.0, 0.0
        share = self._share_of_full(from_flaps_m, y, z)
        fade = max(0.0, 1 - get('sim.fade_per_m') * from_flaps_m)
        full = get('sim.wind_at_flaps_m_s') * opened * fade
        # Calm in the middle, roughest where half of the wind is left.
        inside = min(1.0, share)
        rough = full * (get('sim.swirl_middle_share') * inside
                        + get('sim.swirl_edge_share') * 4 * inside * (1 - inside))
        swirl = [rough * math.sqrt(2 / SWIRLS) * sum(
            math.sin(turn * left_us / 1e6 + a * y + b * z + start) for turn, a, b, start in waves)
            for waves in self._swirls]
        return full * share + swirl[0], swirl[1], swirl[2]

    def wind_at(self, from_flaps_m, z, y=0.0):
        """Only the part that blows downwind, in m/s. A wind sensor feels this."""
        return self.wind_vector(from_flaps_m, y, z)[0]
