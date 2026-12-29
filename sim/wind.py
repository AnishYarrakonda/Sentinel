"""The pretend fan wall and the gust it makes.

Fans push air against the flaps. When the flaps open, the wind at the flaps
builds up, then travels downwind at a steady speed and fades on the way. Real
wind swirls and spreads. This one doesn't, so it can't predict a real gust.
"""

import math


class FanWall:
    def __init__(self, world):
        get = world.settings.get
        self.world = world
        self.rows, self.columns = get('fans.rows'), get('fans.columns')
        self.percent = {(r, c): 0 for r in range(1, self.rows + 1)
                        for c in range(1, self.columns + 1)}
        self.changed_us = 0         # when a fan speed last changed
        self.flap_changes = [(0, 0.0, 0.0)]   # (when, open from, open to). 0 shut, 1 open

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

    def _strength_at_height(self, z):
        """Share of full wind at this height. Air from a row spreads a little."""
        get = self.world.settings.get
        size, blur = get('fans.fan_size_m'), get('sim.row_blur_m')
        total = 0.0
        for row in range(1, self.rows + 1):          # row 1 is the top
            row_z = get('fans.center_height_m') + ((self.rows + 1) / 2 - row) * size
            speeds = [self.percent[row, c] for c in range(1, self.columns + 1)]
            share = sum(speeds) / len(speeds) / get('sim.full_wind_at_percent')
            total += share * math.exp(-((z - row_z) / blur) ** 2)
        return total * size / (blur * math.sqrt(math.pi))

    def wind_at(self, from_flaps_m, z):
        """Wind speed right now at this distance from the flaps, in m/s."""
        get = self.world.settings.get
        if from_flaps_m < 0:
            return 0.0
        # The air here now left the flaps a while ago.
        left_us = self.world.now_us - 1e6 * from_flaps_m / get('sim.front_speed_m_s')
        # Average how open the flaps were over the rise time, so it builds gradually.
        steps = 5
        rise_us = get('sim.rise_ms') * 1000
        opened = sum(self.flaps_open(left_us - rise_us * i / steps) for i in range(steps)) / steps
        if opened == 0:
            return 0.0
        fade = max(0.0, 1 - get('sim.fade_per_m') * from_flaps_m)
        return get('sim.wind_at_flaps_m_s') * opened * fade * self._strength_at_height(z)
