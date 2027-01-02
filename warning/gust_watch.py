"""How the scout decides that a gust just hit it, and what it says about it.

    the wind goes above detect_above_m_s    a gust started, so remember when and where
    watch_before_sending_ms later           send the warning, with the strongest wind so far
    the wind drops below half that limit    the gust is over, so send how long it lasted

Half the limit, so a little noise can't end a gust early. A reading without a
trusted wind changes nothing.
"""

import math

from shared.warning import GustWarning, pack, scout_front_speed


class GustWatch:
    def __init__(self, settings):
        self.settings = settings
        self.limit = settings.get('warning.detect_above_m_s')
        self.watch_ms = settings.get('warning.watch_before_sending_ms')
        self.count = 0
        self.hit_ms = None        # when it started, or None if there is no gust right now
        self.place = None
        self.strongest = 0.0
        self.warned = False

    def feel(self, wind, place, now_ms):
        """Call it with every wind estimate. Returns a warning to send, or None."""
        if wind is None or not math.isfinite(wind) or not all(map(math.isfinite, place)):
            return None
        if self.hit_ms is None:
            if wind <= self.limit:
                return None
            self.hit_ms, self.place = now_ms, tuple(place)
            self.strongest, self.warned = 0.0, False
            self.count = self.count % 65535 + 1
        self.strongest = max(self.strongest, wind)
        if wind < self.limit / 2:
            lasted, self.hit_ms, hit = now_ms - self.hit_ms, None, self.hit_ms
            return self._message(hit, now_ms, lasted) if self.warned else None
        if not self.warned and now_ms - self.hit_ms >= self.watch_ms:
            self.warned = True
            return self._message(self.hit_ms, now_ms, None)
        return None

    def _message(self, hit_ms, now_ms, lasted):
        # The wind estimate says how strong the gust is and how fast it travels.
        return pack(GustWarning(self.count, hit_ms, now_ms, self.strongest,
                                scout_front_speed(self.settings, self.strongest), *self.place, duration_ms=lasted, is_update=lasted is not None))
