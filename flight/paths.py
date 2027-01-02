"""Where a drone should be at every moment of a flight.

A flight goes: straight up from the start spot, across to the start of the path,
around the path, back over the start spot, and then it lands.

A plan is only math. Give it a time and it gives a spot, so the same plan tells
the drone where to go, checks how far off it is, and fills in the log.
"""

import bisect
import math

from shared.settings import PATHS, SettingWrong

TABLE_STEPS = 720          # how finely one lap is measured
FAR_AWAY_LAPS = 10 ** 6    # "keep going until told to finish"


def distance_gone(total_m, speed, speed_up, seconds):
    """How far something has moved if it starts and stops gently."""
    if seconds <= 0 or total_m <= 0:
        return 0.0
    speed = min(speed, math.sqrt(total_m * speed_up))   # too short to reach full speed
    ramp = speed / speed_up
    duration = total_m / speed + ramp
    if seconds >= duration:
        return total_m
    if seconds < ramp:
        return speed_up * seconds ** 2 / 2
    if seconds > duration - ramp:
        return total_m - speed_up * (duration - seconds) ** 2 / 2
    return speed * (seconds - ramp / 2)


def time_needed(total_m, speed, speed_up):
    if total_m <= 0:
        return 0.0
    speed = min(speed, math.sqrt(total_m * speed_up))
    return total_m / speed + speed / speed_up


def between(a, b, share):
    return tuple(p + (q - p) * share for p, q in zip(a, b))


class Straight:
    """A straight move from a to b."""

    def __init__(self, a, b, speed, speed_up):
        self.a, self.b, self.length = a, b, math.dist(a, b)
        self.speed, self.speed_up = speed, speed_up
        self.seconds = time_needed(self.length, speed, speed_up)

    def spot(self, seconds):
        gone = distance_gone(self.length, self.speed, self.speed_up, seconds)
        return between(self.a, self.b, gone / self.length if self.length else 1.0)


class LineLaps:
    """Back and forth on a line, stopping gently at each end. One lap is there and back.

    The line points at the fans and starts at the downwind end. With across_wind it goes sideways
    instead, always the same distance from the fans, and starts at the cooler's end."""

    def __init__(self, center, length, speed, speed_up, across_wind=False):
        x, y, z = center
        dx, dy = (0.0, length / 2) if across_wind else (length / 2, 0.0)
        self.start = (x + dx, y + dy, z)
        self.out = Straight(self.start, (x - dx, y - dy, z), speed, speed_up)
        self.home = Straight(self.out.b, self.start, speed, speed_up)
        self.lap_seconds = 2 * self.home.seconds

    def spot(self, seconds, laps):
        seconds = min(max(seconds, 0.0), self.time_for(laps))
        seconds -= self.lap_seconds * min(int(seconds / self.lap_seconds), laps - 1)
        if seconds <= self.out.seconds:
            return self.out.spot(seconds)
        return self.home.spot(seconds - self.out.seconds)

    def time_for(self, laps):
        return laps * self.lap_seconds

    def laps_to_finish(self, seconds):
        """The fewest laps that still lets it stop gently from here."""
        return max(1, math.ceil(max(seconds, 0.0) / self.lap_seconds))

    def seconds_to_lap_start(self, seconds):
        return -max(seconds, 0.0) % self.lap_seconds


class CurveLaps:
    """Around a closed curve at a steady speed. shape(0 to 1) gives the points of one lap."""

    def __init__(self, shape, speed, speed_up):
        self.shape, self.speed, self.speed_up = shape, speed, speed_up
        self.start = shape(0.0)
        # Measure the curve, so equal times mean equal distances, even on an ellipse.
        self.table, last = [0.0], self.start
        for step in range(1, TABLE_STEPS + 1):
            point = shape(step / TABLE_STEPS)
            self.table.append(self.table[-1] + math.dist(last, point))
            last = point
        self.lap_m = self.table[-1]
        self.lap_seconds = self.lap_m / speed

    def spot(self, seconds, laps):
        gone = distance_gone(laps * self.lap_m, self.speed, self.speed_up, seconds)
        gone = gone % self.lap_m if gone < laps * self.lap_m else self.lap_m
        after = min(max(bisect.bisect_right(self.table, gone), 1), TABLE_STEPS)
        before = after - 1
        share = (gone - self.table[before]) / (self.table[after] - self.table[before])
        return self.shape((before + share) / TABLE_STEPS)

    def time_for(self, laps):
        return time_needed(laps * self.lap_m, self.speed, self.speed_up)

    def laps_to_finish(self, seconds):
        # It starts to slow down one ramp before the end, so leave room for that.
        ramp = self.speed / self.speed_up
        gone = distance_gone(FAR_AWAY_LAPS * self.lap_m, self.speed, self.speed_up, seconds)
        return max(1, math.ceil((gone + self.speed * ramp / 2) / self.lap_m))

    def seconds_to_lap_start(self, seconds):
        gone = distance_gone(FAR_AWAY_LAPS * self.lap_m, self.speed, self.speed_up, seconds)
        return (-gone % self.lap_m) / self.speed


def make_laps(settings, center):
    """The path chosen in [run], centered on a spot. They start at the downwind end,
    except across, which has none and starts at the cooler's end."""
    get = settings.get
    kind = get('run.path')
    speed, speed_up = get('paths.speed_m_s'), get('paths.speed_up_m_s2')
    x, y, z = center
    if kind in ('line', 'across'):
        return LineLaps(center, get('paths.%s_length_m' % kind), speed, speed_up, kind == 'across')
    if kind == 'circle':
        long = wide = get('paths.circle_width_m') / 2
    elif kind == 'ellipse':
        long, wide = get('paths.ellipse_length_m') / 2, get('paths.ellipse_width_m') / 2
    elif kind == 'helix':
        r, rise, turns = (get('paths.helix_width_m') / 2, get('paths.helix_rise_m'),
                          get('paths.helix_turns'))

        def helix(share):          # up to the spot's height, then back down
            angle = 2 * math.pi * 2 * turns * share
            return (x + r * math.cos(angle), y + r * math.sin(angle),
                    z - rise * abs(2 * share - 1))
        return CurveLaps(helix, speed, speed_up)
    else:
        raise SettingWrong('run.path is %r. It has to be one of: %s' % (kind, ', '.join(PATHS)))

    def round_shape(share):
        angle = 2 * math.pi * share
        return (x + long * math.cos(angle), y + wide * math.sin(angle), z)
    return CurveLaps(round_shape, speed, speed_up)


class Plan:
    """One drone's whole flight, up to the moment it lands.

    laps=None keeps going around until finish() is called. path_starts_at_s makes
    two drones start their paths together, even if one has farther to climb. path is the one
    chosen in [run], unless another is given.
    """

    def __init__(self, settings, center, laps=None, moves=True, path_starts_at_s=0.0, path=None):
        get = settings.get
        self.center, self.moves, self.laps = center, moves, laps
        self.path = path or make_laps(settings, center)
        speed, speed_up = get('paths.speed_m_s'), get('paths.speed_up_m_s2')
        height = self.path.start[2] if moves else center[2]
        self.floor_spot = (center[0], center[1], 0.0)
        self.above = (center[0], center[1], height)
        self.climb = Straight(self.floor_spot, self.above, get('flight.climb_speed_m_s'), speed_up)
        self.across = Straight(self.above, self.path.start if moves else self.above,
                               speed, speed_up)
        self.back = Straight(self.across.b, self.above, speed, speed_up)
        self.ready_s = self.climb.seconds + self.across.seconds
        self.path_start_s = max(self.ready_s, path_starts_at_s)

    @property
    def path_end_s(self):
        return self.path_start_s + self.path.time_for(self.laps or FAR_AWAY_LAPS)

    @property
    def end_s(self):
        return self.path_end_s + self.back.seconds

    def finish(self, seconds):
        """Stop at the end of the lap it's on now."""
        laps = self.path.laps_to_finish(seconds - self.path_start_s)
        self.laps = min(laps, self.laps or laps)

    def on_path(self, seconds):
        return self.path_start_s <= seconds < self.path_end_s

    def seconds_to_lap_start(self, seconds):
        return self.path.seconds_to_lap_start(seconds - self.path_start_s)

    def second_lap_s(self):
        """When the second lap begins, in seconds after takeoff. The first one starts from a
        standstill, so it isn't like the others."""
        moving = self.path_start_s + self.path.lap_seconds / 2     # at full speed by now
        return moving + self.seconds_to_lap_start(moving)

    def spot(self, seconds):
        """Where the drone should be this many seconds after takeoff."""
        if seconds < self.climb.seconds:
            return self.climb.spot(seconds)
        if seconds < self.path_start_s:
            # Wait above the start spot first, so both drones arrive together.
            return self.across.spot(seconds - (self.path_start_s - self.across.seconds))
        if seconds < self.path_end_s:
            if not self.moves:
                return self.above
            return self.path.spot(seconds - self.path_start_s, self.laps or FAR_AWAY_LAPS)
        return self.back.spot(seconds - self.path_end_s)

    def speed(self, seconds, step=0.01):
        """How fast that spot is moving, as (x, y, z)."""
        a, b = self.spot(seconds - step), self.spot(seconds + step)
        return tuple((q - p) / (2 * step) for p, q in zip(a, b))


def make_plans(settings, centers, laps=None):
    """Plans for one or two drones that start their paths together. centers: {role: spot}"""
    def moves(role):
        return role != 'scout' or settings.get('run.scout_moves')
    first = {role: Plan(settings, center, laps, moves(role)) for role, center in centers.items()}
    together = max(plan.ready_s for plan in first.values())
    return {role: Plan(settings, center, laps, moves(role), together)
            for role, center in centers.items()}
