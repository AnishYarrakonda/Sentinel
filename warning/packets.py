"""The small messages between the computer and the warning app on each drone.

The first byte says what it is. The rest is a 24-byte warning from shared/warning.py,
with the drone's own clock in front when the drone is the one talking. The app in
warning/drone_app/ uses the same letters, and a test checks that both agree.

The scout only knows its own clock. So on the radio, the times inside a scout warning
are the scout's own milliseconds. flight/gust_side.py turns them into shared time
before the follower's controller sees them.
"""

import struct

from shared.warning import LAYOUT

# computer -> drone
SET_UP = b'C'        # route (1 byte) and how long to hold back (2 bytes, ms)
OWN = b'U'           # "treat this as a gust you just felt"
PASS_ON = b'F'       # send this straight on to the other drone
DELIVER = b'W'       # this is for you
STILL_HERE = b'L'    # "I'm still here". If these stop, the drone lands by itself

# drone -> computer
SET_UP_DONE = b'C'
MADE = b'S'          # the scout made this warning, at this time
PASSED_ON = b'P'     # sent on to the other drone, at this time
ARRIVED = b'A'       # this warning reached me, at this time

# What the landing part of the app (drone_app/src/landing.c) says it's doing
OFF, WATCHING, HOLDING, LANDING, STOPPED, LOCKED = range(6)
STILL_HERE_LAYOUT = struct.Struct('<cHH')     # how long to wait (ms), how fast to land (mm/s)
LANDING_LAYOUT = struct.Struct('<cBHH')       # its answer: what it's doing, and the same two

ROUTES = {'off': 0, 'computer': 1, 'drone_to_drone': 2}
SET_UP_LAYOUT = struct.Struct('<cBH')
FROM_DRONE = struct.Struct('<cI')
MOST_BYTES = 30


def set_up(route, hold_ms):
    return SET_UP_LAYOUT.pack(SET_UP, ROUTES[route], round(hold_ms))


def landing_settings_ok(wait_ms, speed_mm_s):
    """The app refuses anything outside this. The maker's software drops the drone at 2 s."""
    return 500 <= wait_ms <= 1500 and 50 <= speed_mm_s <= 500


def still_here(settings):
    wait_ms = round(1000 * settings.get('limits.land_if_radio_lost_s'))
    speed = round(1000 * settings.get('flight.land_speed_m_s'))
    if not landing_settings_ok(wait_ms, speed):
        raise ValueError('the landing app needs land_if_radio_lost_s from 0.5 to 1.5 and '
                         'land_speed_m_s from 0.05 to 0.5')
    return STILL_HERE_LAYOUT.pack(STILL_HERE, wait_ms, speed)


def read_landing(data):
    """(what it's doing, wait in ms, speed in mm/s), or None if it's another message."""
    if data[:1] != STILL_HERE or len(data) != LANDING_LAYOUT.size:
        return None
    return LANDING_LAYOUT.unpack(data)[1:]


def to_drone(kind, warning):
    return kind + warning


def from_drone(kind, clock_ms, warning):
    return FROM_DRONE.pack(kind, clock_ms) + warning


def read_from_drone(data):
    """(kind, drone's time in ms, warning bytes), or None if it isn't one of ours."""
    if data[:1] == SET_UP_DONE and len(data) == SET_UP_LAYOUT.size:
        return SET_UP_DONE, None, data
    if len(data) != FROM_DRONE.size + LAYOUT.size:
        return None
    kind, clock_ms = FROM_DRONE.unpack(data[:FROM_DRONE.size])
    if kind not in (MADE, PASSED_ON, ARRIVED):
        return None
    return kind, clock_ms, data[FROM_DRONE.size:]
