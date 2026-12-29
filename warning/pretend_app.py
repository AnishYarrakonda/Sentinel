"""Pretend copy of the app in drone_app/, for the pretend drones.

tests/test_warning_routes.py runs the real C code next to this and checks that both answer
the same.
"""

from shared.warning import LAYOUT
from warning import packets


class PretendApp:
    """hear_computer() and hear_drone() are the two ways a message comes in."""

    def __init__(self, time, other_delay_ms=(1, 3)):
        self.time, self.other_delay_ms = time, other_delay_ms
        self.drone = None             # filled in by PretendDrone
        self.other = None             # the app on the other drone
        self.route, self.hold_ms = 0, 0
        self.waiting = None           # (drone's time in ms, warning)
        self.lose_messages = False    # drone to drone has no "did you get that?"
        self.on_the_way = []

    def clock_ms(self):
        return self.drone.clock_us() // 1000

    def _tell_computer(self, kind, warning, clock_ms=None):
        self.drone.send_up_to_computer(packets.from_drone(
            kind, self.clock_ms() if clock_ms is None else clock_ms, warning))

    def _broadcast(self, warning):
        if not self.lose_messages:
            when = self.time.now_us() + 1000 * self.time.random.uniform(*self.other_delay_ms)
            self.on_the_way.append((when, warning))

    def hear_computer(self, data):
        kind, rest = data[:1], data[1:]
        if kind == packets.SET_UP and len(data) == packets.SET_UP_LAYOUT.size:
            _, self.route, self.hold_ms = packets.SET_UP_LAYOUT.unpack(data)
            self.waiting = None
            self.drone.send_up_to_computer(data)
        elif len(rest) != LAYOUT.size:
            return
        elif kind == packets.OWN:
            self.send_own(rest)
        elif kind == packets.PASS_ON:
            self._broadcast(rest)
            self._tell_computer(packets.PASSED_ON, rest)
        elif kind == packets.DELIVER:
            self._tell_computer(packets.ARRIVED, rest)

    def send_own(self, warning):
        """What the scout's own wind estimate calls when it feels a gust."""
        if self.route == packets.ROUTES['off']:
            return
        now = self.clock_ms()
        self._tell_computer(packets.MADE, warning, now)
        if self.route == packets.ROUTES['drone_to_drone']:
            if self.hold_ms:
                if self.waiting:                 # don't lose the one already waiting
                    self._broadcast(self.waiting[1])
                self.waiting = (now + self.hold_ms, warning)
            else:
                self._broadcast(warning)

    def hear_drone(self, warning):
        self._tell_computer(packets.ARRIVED, warning)

    def tick(self):
        if self.waiting and self.clock_ms() >= self.waiting[0]:
            warning, self.waiting = self.waiting[1], None
            self._broadcast(warning)
        due = [w for when, w in self.on_the_way if when <= self.time.now_us()]
        self.on_the_way = [item for item in self.on_the_way if item[0] > self.time.now_us()]
        for warning in due:
            if self.other and self.other.drone.radio:
                self.other.hear_drone(warning)


def connect_apps(time):
    """A pair of apps that can hear each other: (scout's, follower's)."""
    scout, follower = PretendApp(time), PretendApp(time)
    scout.other, follower.other = follower, scout
    return scout, follower
