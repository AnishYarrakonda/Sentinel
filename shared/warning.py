"""The warning message, the delay queue and the arrival time.

The scout warning and the reference warning use the same message, the same
queue and the same arrival math. Nothing in the message says which one it is,
so the follower can't treat them differently.

                      scout warning              reference warning
  hit_time_ms         when the scout felt it     when the flap switch closed
  x, y, z             where the scout was        the flaps
  strength_m_s        the scout's estimate       measured before the test
  travel_speed_m_s    the same estimate times    distance / measured travel time
                      front_speed_share

Times in a message are shared time (see clocks.py), so both drones and the
computer mean the same moment.

A gust can't say how long it lasted while it is still blowing. So the first
message goes out with duration_ms = None, and a second one with the same
gust_number follows when the gust is over.
"""

import struct
from dataclasses import dataclass

# 24 bytes, little end first, the way the drone's chip stores numbers.
# version, is_update, gust_number, hit_time_ms, sent_time_ms,
# strength in mm/s, travel speed in mm/s, x, y and z in mm, duration in ms
LAYOUT = struct.Struct('<BBHIIHHhhhH')
VERSION = 1
NOT_KNOWN_YET = 0xFFFF


@dataclass(frozen=True)
class GustWarning:
    gust_number: int          # counts warnings in this run. Says nothing about the schedule
    hit_time_ms: int          # when the gust hit, in shared time
    sent_time_ms: int         # when this message was sent, in shared time
    strength_m_s: float       # how strong the gust is
    travel_speed_m_s: float   # how fast it is moving downwind
    x_m: float                # where it was felt
    y_m: float
    z_m: float
    duration_ms: int | None = None   # how long it lasted, or None if it's still blowing
    is_update: bool = False   # True for the second message about the same gust


def pack(warning):
    """Turn a warning into bytes for the radio. Refuses a value that doesn't fit."""
    duration = NOT_KNOWN_YET if warning.duration_ms is None else round(warning.duration_ms)
    if warning.duration_ms is not None and duration >= NOT_KNOWN_YET:
        raise ValueError('the gust is too long for the warning message')
    try:
        return LAYOUT.pack(
            VERSION, warning.is_update, warning.gust_number,
            round(warning.hit_time_ms), round(warning.sent_time_ms),
            round(warning.strength_m_s * 1000), round(warning.travel_speed_m_s * 1000),
            round(warning.x_m * 1000), round(warning.y_m * 1000), round(warning.z_m * 1000),
            duration)
    except (struct.error, ValueError, OverflowError) as why:
        raise ValueError('this warning does not fit in the message: %s' % why)


def unpack(data):
    if len(data) != LAYOUT.size:
        raise ValueError('a warning is %d bytes, but this has %d' % (LAYOUT.size, len(data)))
    (version, is_update, number, hit, sent, strength, speed, x, y, z,
     duration) = LAYOUT.unpack(data)
    if version != VERSION:
        raise ValueError('this warning is version %d, but this code reads version %d'
                         % (version, VERSION))
    return GustWarning(number, hit, sent, strength / 1000, speed / 1000,
                   x / 1000, y / 1000, z / 1000,
                   None if duration == NOT_KNOWN_YET else duration, bool(is_update))


class DelayQueue:
    """Holds every warning for the added delay, then lets it out.

    Both kinds of warning go through this one queue.
    """

    def __init__(self, added_delay_ms):
        if added_delay_ms < 0:
            raise ValueError('the added delay can not be negative')
        self.added_delay_ms = added_delay_ms
        self._waiting = []

    def put(self, data, now_ms):
        """Add a message when it arrives."""
        self._waiting.append((now_ms + self.added_delay_ms, data))

    def take_ready(self, now_ms):
        """Every message whose wait is over, oldest first."""
        ready = [data for release, data in self._waiting if release <= now_ms]
        self._waiting = [item for item in self._waiting if item[0] > now_ms]
        return ready


def hold_before_sending_ms(settings, warning):
    """How long the sender waits first, so both kinds of warning are equally fresh.

    Through the computer, the scout's warning makes two radio hops and the
    reference makes one. Drone to drone it is the other way around. The one with
    the shorter trip waits as long as one hop. warning is 'scout' or 'reference'.
    """
    shorter = 'reference' if settings.get('run.warning_route') == 'computer' else 'scout'
    return settings.get('warning.radio_hop_ms') if warning == shorter else 0


def scout_front_speed(settings, wind_m_s):
    """How fast the front of the gust moves, worked out from the wind the scout felt.

    Addendum 1 says it moves as fast as the wind itself, which is a share of 1. Phase 0 measures
    the real share. Only the scout's warning needs this: the reference warning already carries a
    measured speed.
    """
    return wind_m_s * settings.get('warning.front_speed_share')


def arrival_time_ms(settings, warning, follower_x_m):
    """When the gust reaches the follower, in shared time. None if we can't tell.

    Travel time = distance still to go along the wind / how fast the gust moves.
    """
    speed = warning.travel_speed_m_s
    distance = follower_x_m - warning.x_m
    if not speed >= settings.get('warning.min_travel_speed_m_s') or not distance >= 0:
        return None   # written as 'not (good)' so a broken number also lands here
    return warning.hit_time_ms + 1000 * distance / speed
