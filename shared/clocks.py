"""Lines up the clocks of the Arduino, the drones and the computer.

Every device counts time from its own start, and some run a little fast or slow.
"Shared time" is the computer's time since the session began, in microseconds.

To compare two clocks, the computer sends a message and the device answers with
its own time. If the trip there and the trip back take equally long, the device
answered exactly halfway between sending and receiving. The quickest round trip
is the best one to use, because it leaves the least room for error.

    match = ClockMatch(wraps_at_us=4294967296)
    match.add([(sent, device_time, received), ...])
    match.to_shared_us(device_time)
"""

from collections import namedtuple

Check = namedtuple('Check', 'device_us shared_us offset_us uncertainty_us round_trips')

MIN_GAP_US = 1_000_000   # two checks closer than this can't show how fast a clock runs
MAX_RATE_ERROR = 0.02    # no working clock is 2 percent off, so that means the device restarted


def measure_offset(round_trips):
    """The clock offset from a list of (sent, device time, received).

    offset = device time minus shared time. The true offset is never further
    away than the uncertainty, which is half of the quickest round trip.
    """
    good = [trip for trip in round_trips if trip[2] >= trip[0]]
    if not good:
        raise ValueError('no usable round trips, so the clock offset is unknown')
    sent, device, received = min(good, key=lambda trip: trip[2] - trip[0])
    middle = (sent + received) / 2
    return Check(device, middle, device - middle, (received - sent) / 2, len(good))


class ClockMatch:
    """Turns one device's times into shared time.

    With one clock check it only shifts the time. With two or more it also
    corrects for a clock that runs fast or slow.
    """

    def __init__(self, wraps_at_us=None):
        self.wraps_at_us = wraps_at_us
        self.checks = []
        self._last = None

    def _unwrap(self, device_us):
        """Undo a counter that went back to zero.

        Picks the time closest to the last one seen, so ask about times within
        half a wrap of each other (over 35 minutes for the Arduino).
        """
        if self.wraps_at_us and self._last is not None:
            device_us += self.wraps_at_us * round((self._last - device_us) / self.wraps_at_us)
        self._last = device_us
        return device_us

    def add(self, round_trips):
        """Do one clock check. Do one before each gust and one after."""
        check = measure_offset([(sent, self._unwrap(device), received)
                                for sent, device, received in round_trips])
        if self.checks and check.shared_us - self.checks[-1].shared_us < MIN_GAP_US:
            raise ValueError('clock checks have to be at least 1 second apart')
        if self.checks:
            before = self.checks[-1]
            rate = (check.device_us - before.device_us) / (check.shared_us - before.shared_us)
            if abs(rate - 1) > MAX_RATE_ERROR:
                raise ValueError('this device restarted since the last clock check, so its times '
                                 "can't be compared. Start a new ClockMatch for it")
        self.checks.append(check)
        return check

    def to_shared_us(self, device_us):
        if not self.checks:
            raise ValueError('no clock check yet, so this time means nothing')
        device_us = self._unwrap(device_us)
        if len(self.checks) == 1:
            return device_us - self.checks[0].offset_us
        # Use the two neighboring checks, or the closest two at either end.
        after = 1
        while after < len(self.checks) - 1 and self.checks[after].device_us < device_us:
            after += 1
        a, b = self.checks[after - 1], self.checks[after]
        share = (device_us - a.device_us) / (b.device_us - a.device_us)
        return a.shared_us + share * (b.shared_us - a.shared_us)
