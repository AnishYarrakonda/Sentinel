"""When will the gust reach the follower, and is it safe to brace for it?

Addendum 1, section 3: time left = distance still to go along the wind / wind speed.
The math is in shared/warning.py. This adds the cases where the answer can't be
trusted. Then the follower must not brace at all, because leaning at the wrong
moment is worse than not leaning.
"""

import math
from dataclasses import dataclass

from shared.warning import arrival_time_ms


@dataclass(frozen=True)
class Arrival:
    time_ms: float | None    # when it arrives, in shared time. None if we can't tell
    left_ms: float | None    # how long until then. Below zero means it already passed
    brace: bool              # True only if there is still time to do something
    why_not: str | None = None


def estimate(settings, warning, follower_x_m, now_ms):
    """Work it out again whenever the follower has moved."""
    if not math.isfinite(follower_x_m):
        return Arrival(None, None, False, "the follower's position is broken")
    if not follower_x_m >= warning.x_m:
        return Arrival(None, None, False, 'the follower is upwind of where the gust was felt')
    time_ms = None
    if warning.travel_speed_m_s is not None:
        time_ms = arrival_time_ms(settings, warning, follower_x_m)
    if time_ms is None:
        return Arrival(None, None, False, 'the wind speed is missing or too low')
    left = time_ms - now_ms
    if left <= 0:
        return Arrival(time_ms, left, False, 'the gust already passed')
    return Arrival(time_ms, left, True)
