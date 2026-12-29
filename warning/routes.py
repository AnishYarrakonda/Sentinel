"""Carries warnings to the follower, by either route.

    computer:        scout -> computer -> follower
    drone_to_drone:  scout -> follower

The reference warning has to arrive just as fresh as the scout's, so it uses the
same last link:

    computer:        computer -> follower            one hop less than the scout's
    drone_to_drone:  computer -> scout -> follower   one hop more than the scout's

Whichever would be fresher is held back by one measured hop (warning.radio_hop_ms).
rig/ holds the reference back. The scout's app holds the scout's own warning back.
"""

from warning import packets
from warning.packets import ARRIVED, DELIVER, MADE, OWN, PASS_ON, PASSED_ON, SET_UP_DONE


def scout_hold_ms(settings, route):
    """How long the scout waits before it sends its own warning."""
    return settings.get('warning.radio_hop_ms') if route == 'drone_to_drone' else 0


class Routes:
    """send: {'scout': function(bytes), 'follower': function(bytes)}, each True if it was sent.

    on_event(name, role, clock_ms, data) hears about every step: made, passed_on, arrived.
    clock_ms is the drone's own time.
    """

    def __init__(self, route, send, on_event):
        self.route, self.send, self.on_event = route, send, on_event
        self.scout_may_warn = False       # True only in a scout-warning test
        self.ready = {'scout': False, 'follower': False}
        self.failed = 0                   # messages that couldn't be sent

    def set_up(self, scout_may_warn, hold_ms):
        """Tell the scout's app what to do with its own warnings. Both apps answer."""
        self.scout_may_warn = scout_may_warn
        self.ready = {'scout': False, 'follower': False}
        self._send('scout', packets.set_up(self.route if scout_may_warn else 'off', hold_ms))
        self._send('follower', packets.set_up('off', 0))

    def is_ready(self):
        return all(self.ready.values())

    def _send(self, role, data):
        if not self.send[role](data):
            self.failed += 1
            return False
        return True

    def scout_warns(self, data):
        """The computer worked out that the scout felt a gust."""
        return self.scout_may_warn and self._send('scout', OWN + data)

    def send_reference(self, data):
        if self.route == 'computer':
            return self._send('follower', DELIVER + data)
        return self._send('scout', PASS_ON + data)

    def receive(self, role, packet):
        """A message from the app on a drone."""
        read = packets.read_from_drone(packet)
        if read is None:
            return
        kind, clock_ms, data = read
        if kind == SET_UP_DONE:
            self.ready[role] = True
        elif kind == MADE and role == 'scout' and self.scout_may_warn:
            self.on_event('made', role, clock_ms, data)
            if self.route == 'computer':
                self._send('follower', DELIVER + data)
        elif kind == PASSED_ON:
            self.on_event('passed_on', role, clock_ms, data)
        elif kind == ARRIVED and role == 'follower':
            self.on_event('arrived', role, clock_ms, data)
