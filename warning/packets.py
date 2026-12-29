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

# drone -> computer
SET_UP_DONE = b'C'
MADE = b'S'          # the scout made this warning, at this time
PASSED_ON = b'P'     # sent on to the other drone, at this time
ARRIVED = b'A'       # this warning reached me, at this time

ROUTES = {'off': 0, 'computer': 1, 'drone_to_drone': 2}
SET_UP_LAYOUT = struct.Struct('<cBH')
FROM_DRONE = struct.Struct('<cI')
MOST_BYTES = 30


def set_up(route, hold_ms):
    return SET_UP_LAYOUT.pack(SET_UP, ROUTES[route], round(hold_ms))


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
