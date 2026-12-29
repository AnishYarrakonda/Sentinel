"""Turns one drone's times into shared time, while it flies.

The drone stamps every reading with its own clock. We can't ask it the time
without extra code on the drone, so we use two things that are always there:

  - every reading: when the drone stamped it, and when it arrived
  - a ping: how long a message takes to go there and back

The quickest reading took about half of the quickest ping. That gives the clock
offset, and it can't be off by more than half a ping (a few milliseconds).

Pings go out at the same steady pace all flight, so they can't hint at a gust.
"""

from shared.clocks import ClockMatch

CHECK_EVERY_US = 2_000_000


class DroneClock:
    def __init__(self, settings):
        self.match = ClockMatch(settings.get('drone_clock.wraps_at_us'))
        self.checks = []          # every check, for clocks.csv
        self.problem = None
        self._best = None         # (time on the way, device time, arrival)
        self._ping = None
        self._since = None

    def saw_ping(self, round_trip_us):
        self._ping = round_trip_us if self._ping is None else min(self._ping, round_trip_us)

    def saw_reading(self, device_us, arrived_us):
        if self._since is None:
            self._since = arrived_us
        way = arrived_us - device_us      # includes the unknown offset, but only the smallest matters
        if self._best is None or way < self._best[0]:
            self._best = (way, device_us, arrived_us)
        if arrived_us - self._since >= CHECK_EVERY_US and self._ping is not None:
            self._check(arrived_us)

    def _check(self, now_us):
        _, device_us, arrived_us = self._best
        trip = (arrived_us - self._ping, device_us, arrived_us)
        self._best, self._since = None, now_us
        if self.problem:
            return
        try:
            self.checks.append(self.match.add([trip]))
        except ValueError as why:
            # This must never stop the program while a drone is in the air.
            if 'restarted' in str(why):
                self.problem = str(why)

    @property
    def ready(self):
        return bool(self.checks) and not self.problem

    def live_us(self, device_us):
        """Shared time right now. Uses the newest check only."""
        return device_us - self.checks[-1].offset_us if self.checks else None

    def device_us(self, shared_us):
        """The other way around: what the drone's own clock says at that moment."""
        return shared_us + self.checks[-1].offset_us

    def logged_us(self, device_us):
        """Shared time for the log, using the checks before and after. Best done after a flight."""
        return self.match.to_shared_us(device_us) if self.checks else None
