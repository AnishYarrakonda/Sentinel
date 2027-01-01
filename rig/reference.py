"""The reference warning, made from the flap switch.

This is the only code that turns the switch time into a message. session.py
makes one of these for a gust with a reference warning, and for no other gust.
"""

from shared.coordinates import flaps_x, follower_spot
from shared.warning import GustWarning, hold_before_sending_ms, pack


class ReferenceWarning:
    def __init__(self, settings, gust_number, arduino_clock, time, send, write_event):
        """settings are the ones of this gust. send(data) hands the bytes to the flight side."""
        self.settings, self.gust_number, self.time = settings, gust_number, time
        self.to_shared_us, self.send = arduino_clock.to_shared_us, send
        self.write_event = write_event
        self.hold_ms = hold_before_sending_ms(settings, 'reference')
        self.first_sent_us = None

    def switch_closed(self, switch_us):
        """The gust just started. Nobody knows yet how long it will last."""
        self._send(switch_us, None)

    def gust_over(self, switch_us, close_us):
        """The second message, which adds how long the gust lasted."""
        self._send(switch_us, (self.to_shared_us(close_us) - self.to_shared_us(switch_us)) / 1000)

    def _send(self, switch_us, lasted_ms):
        get, now_us = self.settings.get, self.time.now_us
        x, y, z = follower_spot(self.settings)
        gust = 'gusts.%s.' % get('run.gust_type')
        travel_s = get(gust + 'travel_time_%s_ms' % get('run.spacing')) / 1000
        data = pack(GustWarning(
            self.gust_number, self.to_shared_us(switch_us) / 1000, now_us / 1000,
            get(gust + 'reference_strength_m_s'),
            (x - flaps_x(self.settings)) / travel_s, flaps_x(self.settings), y, z,
            duration_ms=lasted_ms, is_update=self.first_sent_us is not None))
        if self.first_sent_us is None:
            self.first_sent_us = now_us
        # Not 'warning_sent': flight/gust_side.py writes that when it really goes to the radio.
        self.write_event('reference_ready', 'computer', 'computer', now_us, now_us, None,
                         'held back %s ms' % self.hold_ms)
        # The scout's warning makes one more radio trip, so this one waits as long.
        self.time.after(self.hold_ms * 1000, lambda: self.send(data))
