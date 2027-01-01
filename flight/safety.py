"""The safety rules: what counts as trouble, and what each drone does about it.

Each drone is always doing one of these, and can only move down the list:

  waiting   on the floor, not told to take off yet
  flying    following its plan
  landing   coming down gently, holding its spot
  level     coming down gently and level, because it doesn't know where it is
            sideways. It can slide.
  down      landed, being told to keep its motors off
  off       motors cut
  alone     no radio link. Our app on the drone lands it, and we can't do anything
"""

import math

from warning.packets import LANDING

STEPS = {'waiting': 0, 'flying': 0, 'landing': 1, 'level': 2, 'down': 3, 'off': 3,
         'alone': 3}
APP_SILENT_US = 1_000_000  # land if our app leaves us without an answer this long
FLIPPED = 0b11100000       # the drone's own flags for tumbled, locked and crashed

WHAT_HAPPENS = {'landing': 'Landing.', 'level': 'It comes down level and may slide.',
                'off': 'Its motors go off.',
                'alone': "It can't hear us, not even ENTER. It should land by itself."}


class TrackingWatch:
    """Notices when Lighthouse stops giving fresh angles.

    The drone's own "is Lighthouse working" answer only changes once a second. The
    angle a base station measures changes every time its beam sweeps past (about 50
    times a second), so an angle that stays exactly the same means no new sweep.
    """

    def __init__(self, limit_us):
        self.limit_us = limit_us
        self.angles = None
        self.fresh_us = None       # drone time of the last new angle
        self.lost = False

    def look(self, device_us, angles):
        """Returns 'tracking_lost' or 'tracking_back' when that changes, or None."""
        new = self.angles is None or any(a != b and math.isfinite(a)
                                         for a, b in zip(angles, self.angles))
        self.angles = angles
        if new:
            self.fresh_us = device_us
            if self.lost:
                self.lost = False
                return 'tracking_back'
        elif not self.lost and device_us - self.fresh_us > self.limit_us:
            self.lost = True
            return 'tracking_lost'
        return None

    def gone_ms(self, device_us):
        return 0.0 if self.fresh_us is None else (device_us - self.fresh_us) / 1000


def distance(a, b):
    return math.dist(a, b) if all(map(math.isfinite, a)) else math.nan


def app_silent(state, now_us):
    """True if our landing app has left "I'm still here" without an answer for too long.

    It counts from the first one without an answer. So if our own program got stuck and
    asked nothing for a while, that isn't blamed on the app.
    """
    return state.asked_us is not None and now_us - state.asked_us > APP_SILENT_US


def find_trouble(settings, state, now_us):
    """(what is wrong, what that drone should do), or None if it's fine.

    state is a DroneState from flight.py. Written as 'not (good)' where a broken
    number (NaN) has to count as trouble.
    """
    get = settings.get
    reading = state.reading
    if not state.link.is_open():
        return 'lost its radio link', 'alone'
    if now_us - state.heard_us > get('limits.land_if_radio_lost_s') * 1e6:
        return 'stopped sending readings', 'landing'
    if reading['flags'] & FLIPPED:
        return 'flipped, crashed or locked itself', 'off'
    # It needs its height and tilt to land at all.
    if not all(math.isfinite(reading[n]) for n in ('z_m', 'roll_deg', 'pitch_deg')):
        return 'does not know its height or tilt', 'off'
    if reading['z_m'] > get('room.ceiling_m') - get('flight.cut_if_above_ceiling_gap_m'):
        return 'kept going up', 'off'
    # From here on our app decides, not us. It's not going where we ask any more.
    if state.app and state.app[0] >= LANDING:
        return 'did not hear us for a while, so it is landing by itself', 'landing'
    if not all(math.isfinite(reading[n]) for n in ('x_m', 'y_m')):
        return 'does not know its sideways position', 'level'
    if state.tracking.gone_ms(reading['sender_time_us']) > get('flight.land_if_tracking_lost_ms'):
        return 'lost Lighthouse tracking', 'level'
    if state.doing in ('flying', 'landing'):
        off = distance(state.place(), state.goal)
        if off > get('flight.cut_if_off_spot_m'):
            return 'kept drifting away', 'off'
        if state.doing == 'flying' and off > get('limits.land_if_off_spot_m'):
            return 'was %.2f m from its spot' % off, 'landing'
    if state.doing == 'flying' and state.low_since_us is not None and (
            now_us - state.low_since_us > get('flight.low_battery_for_s') * 1e6):
        return 'has a low battery (%.2f V)' % reading['battery_v'], 'landing'
    # It still flies fine, but nothing would land it if it lost its radio now.
    if app_silent(state, now_us):
        return 'has a landing app that stopped answering', 'landing'
    return None
