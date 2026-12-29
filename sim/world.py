"""The pretend clock, and pretend cables and radio links between devices.

Nothing here waits in real time. The world keeps a list of things that will
happen and jumps from one to the next, so 20 pretend seconds take about 1.
The same random seed always gives exactly the same run.
"""

import heapq
import random


class World:
    def __init__(self, settings, seed):
        self.settings = settings
        self.random = random.Random(seed)
        self.now_us = 0           # true time. The computer's clock shows the same
        self._coming_up = []
        self._count = 0

    def after(self, delay_us, action):
        """Do action() this much later."""
        self._count += 1   # keeps two things at the same moment in order
        heapq.heappush(self._coming_up, (self.now_us + max(0, round(delay_us)),
                                         self._count, action))

    def every(self, period_us, action):
        def again():
            action()
            self.after(period_us, again)
        self.after(period_us, again)

    def run_for(self, duration_us):
        end = self.now_us + round(duration_us)
        while self._coming_up and self._coming_up[0][0] <= end:
            self.now_us, _, action = heapq.heappop(self._coming_up)
            action()
        self.now_us = end


class DeviceClock:
    """A device's own clock: starts at its own number and runs a bit off."""

    def __init__(self, world, start_us, rate, wraps_at_us=None, tick_us=1):
        self.world, self.start_us, self.rate = world, start_us, rate
        self.wraps_at_us, self.tick_us = wraps_at_us, tick_us

    def now_us(self):
        time = int(self.start_us + self.world.now_us * self.rate)
        time -= time % self.tick_us
        return time % self.wraps_at_us if self.wraps_at_us else time


class Link:
    """A one-way cable or radio link. Messages arrive late, and in order."""

    def __init__(self, world, kind, receive):
        """kind is 'usb' or 'radio'. receive(message) runs when one arrives."""
        get = world.settings.get
        self.world, self.receive = world, receive
        self.delay_us = get('sim.%s_delay_ms' % kind) * 1000
        self.jitter_us = get('sim.%s_jitter_ms' % kind) * 1000
        self.loss = get('sim.radio_loss') if kind == 'radio' else 0.0
        self._last_arrival = 0

    def send(self, message):
        if self.world.random.random() < self.loss:
            return
        arrival = self.world.now_us + self.delay_us + self.world.random.uniform(0, self.jitter_us)
        arrival = max(arrival, self._last_arrival)
        self._last_arrival = arrival
        self.world.after(arrival - self.world.now_us, lambda: self.receive(message))
