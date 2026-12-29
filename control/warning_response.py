"""How the follower braces for a gust: a small lean into the wind, on time.

PID and the learning controller use this exact same code, so the only thing
that differs between them is the learning part. This file never finds out which
controller is flying.

    lean wanted = degrees per m/s  x  how strong the warning says the gust is

    starts   start_early_ms before the gust should arrive
    holds    as long as the gust lasts, or hold_ms if nobody knows yet
    fades    gently back to zero

No warning means exactly 0.0, not almost zero.
"""

import math


class WarningResponse:
    def __init__(self, settings):
        get = settings.get
        self.most = get('warning_response.max_lean_deg')
        self.per_wind = get('warning_response.lean_deg_per_m_s')
        self.early = get('warning_response.start_early_ms')
        self.hold = get('warning_response.hold_ms')
        self.max_hold = get('warning_response.max_hold_ms')
        self.rise = self.most / get('warning_response.rise_ms')    # degrees per ms
        self.fade = self.most / get('warning_response.fade_ms')
        self.reset()

    def reset(self):
        """Start from nothing: no warning and no lean."""
        self.forget()
        self.lean = 0.0            # how much it leans into the wind now, 0 or more
        self.last_ms = None

    def forget(self):
        """Drop the last gust's warning. A lean that is still on fades out, so nothing jumps."""
        self.number = None         # which gust this is about
        self.start = self.end = None
        self.size = 0.0

    def warn(self, warning, arrival_ms):
        """Take in a warning. arrival_ms is in shared time, or None if we can't tell."""
        lasts = self.hold if warning.duration_ms is None else warning.duration_ms
        numbers = (arrival_ms, warning.strength_m_s, lasts)
        if any(n is None or not math.isfinite(n) for n in numbers) or warning.strength_m_s <= 0:
            return
        lasts = max(0.0, min(self.max_hold, lasts))
        if warning.gust_number == self.number:
            # The second message about a gust only adds how long it lasted.
            if warning.is_update:
                self.end = self.start + self.early + lasts
            return
        if warning.is_update:
            return                 # its first message got lost, so the gust is already over
        self.number = warning.gust_number
        self.start = arrival_ms - self.early
        self.end = arrival_ms + lasts
        self.size = min(self.most, self.per_wind * warning.strength_m_s)

    def lean_deg(self, now_ms):
        """Extra lean along x right now. Minus means into the wind, toward the fans."""
        passed = 0.0 if self.last_ms is None else max(0.0, now_ms - self.last_ms)
        self.last_ms = now_ms
        wanted = self.size if self.start is not None and self.start <= now_ms < self.end else 0.0
        if wanted > self.lean:
            self.lean = min(wanted, self.lean + self.rise * passed)
        else:
            self.lean = max(wanted, self.lean - self.fade * passed)
        return -self.lean if self.lean > 0 else 0.0
