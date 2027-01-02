"""One real drone for the app: connecting to it, and looking at it while it sits on the floor.

The flying isn't here. fly() in flight/fly_path.py does that, the same as in Terminal. Only
Radio opens the radio, and only `python -m drone_app --real` makes one.
"""

import math
import time

from flight import two_marks
from flight.safety import distance
from warning import packets

STILL_HERE_EVERY_US = 200_000      # the same as in a flight
QUIET_US = 1_000_000               # connected, but nothing heard for this long
HELP = ('Is it on? Is the radio plugged into this computer? Close the Crazyflie app and every '
        'other Sentinel program, because only one of them can use the radio')


class NoDrone(Exception):
    """It didn't connect. The words are for the screen."""


class Radio:
    def __init__(self):
        from flight.radio_drone import RadioDrone, address_for, start_radio    # the only place
        self.make, self.address_for = RadioDrone, address_for
        start_radio()
        self.began = time.monotonic_ns()
        self.sleep = time.sleep

    def now_us(self):
        return (time.monotonic_ns() - self.began) // 1000

    def connect(self, name, settings):
        """The drone, or NoDrone. It can take 40 seconds to give up."""
        link = self.make(name, self.address_for(settings, name), self.now_us)
        try:
            if not link.connect(settings.get('logging.drone_rate_hz')):
                raise NoDrone('%s is not answering. %s.' % (name, HELP))
        except NoDrone:
            raise
        except Exception as why:           # cflib has many kinds of errors. It's on the floor
            link.close()
            raise NoDrone("%s answered, but its readings didn't start (%s: %s). Turn it off and "
                          'on, then try again.' % (name, type(why).__name__, why)) from why
        return link


class Watcher:
    """What a connected drone says while nobody is flying it. It can't start a motor: it only
    listens, and says "still here" so our landing app answers."""

    def __init__(self, link, settings, now_us):
        self.link, self.settings, self.now_us = link, settings, now_us
        self.tracking = two_marks.StationWatch(
            settings.get('limits.skip_if_tracking_lost_ms') * 1000, settings.get('flight.listen_s'))
        self.still_here = packets.still_here(settings)
        self.reading = self.app = self.said_us = None
        self.heard_us, self.app_us = now_us(), -math.inf

    def look(self):
        """Read everything that came in."""
        now = self.now_us()
        while self.link.readings:
            self.heard_us, self.reading = self.link.readings.popleft()
            self.tracking.look(self.reading['sender_time_us'], self.reading['angles'])
        while self.link.packets:
            arrived, data = self.link.packets.popleft()
            answer = packets.read_landing(data)
            if answer:
                self.app, self.app_us = answer, arrived
        self.link.echoes.clear()
        if self.said_us is None or now - self.said_us >= STILL_HERE_EVERY_US:
            self.said_us = now
            self.link.send_packet(self.still_here)

    def quiet(self):
        return self.now_us() - self.heard_us > QUIET_US


def rows(settings, name, reading, tracking, app_answers):
    """The list on the screen, with what each number has to be. flight.py decides, at the
    checks. This is only so a person sees a problem coming."""
    get = settings.get
    x1 = two_marks.MARKS[name][0]
    off = distance((reading['x_m'], reading['y_m'], 0.0), (*x1, 0.0))
    yaw, volts = reading['yaw_deg'], reading['battery_v']
    shares = tracking.heard()
    least_v, near, turned = (get('battery.min_takeoff_v'), get('flight.start_spot_ok_m'),
                             get('flight.start_heading_ok_deg'))

    def row(title, value, ok, needs):
        return {'name': title, 'value': value, 'ok': bool(ok), 'needs': needs}
    found = [row('Station %d' % n, '%.0f%%' % (100 * share), share >= two_marks.LEAST_HEARD,
                 'needs %.0f%%' % (100 * two_marks.LEAST_HEARD)) for n, share in enumerate(shares, 1)]
    return found + [
        row('Battery', '%.2f V' % volts, volts >= least_v, 'needs %.1f V' % least_v),
        row('From X 1', '%.0f cm' % (100 * off) if math.isfinite(off) else 'not known',
            off <= near, '%.0f cm or less' % (100 * near)),
        row('Turned', '%.0f°' % yaw if math.isfinite(yaw) else 'not known', abs(yaw) <= turned,
            '%.0f° or less' % turned),
        row('Landing app', 'answers' if app_answers else 'no answer', app_answers, 'has to answer')]
