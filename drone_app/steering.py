"""Lets a person move the target while the drone flies.

Pretend drones can be moved on every flight. A real one only in Free flight (see README.md),
and that has never run on a real drone.

SteeredPlan stands in for a plan from flight/. The flight asks it where the drone should be, and
it answers: where the plan says, plus how far a person has moved it. So the path keeps its shape
and moves as a whole. The safety checks in flight/ ask the same question, so they follow the
moved target. They also ask about a moment ago, and get where the target was then.

Everything is gentle. The target speeds up and slows down by paths.speed_up_m_s2, stops when a
key or the mouse is let go, and slows down before the edge of where the path still fits.
"""

import bisect
import math

from drone_app import setups
from flight.flight import Flight
from flight.paths import LineLaps, make_plans
from flight.room_check import room_problems
from shared.coordinates import follower_spot

STEP_S = 0.01
KEEP_S = 3.0                       # how long it remembers where the target was
SETTLE_PER_S = 20.0                # how quickly it eases into its final spot
SPARE = 0.9                        # brakes a little early, so it never has to brake harder


class SteeredPlan:
    def __init__(self, ready):
        get = ready.settings.get
        self.base, self.settings = ready.plan, ready.settings
        self.floor_spot = self.base.floor_spot
        self.on_a_path = ready.kind is Flight        # the X flights keep their height and speed
        self.can_rise = self.on_a_path or ready.free
        self.height = self.settings.get('positions.follower_height_m') if self.on_a_path else \
            self.base.above[2]
        self.gently = get('paths.speed_up_m_s2')
        self.fastest = get('drone_app.steer_speed_m_s')
        self.forget_s = get('drone_app.steer_forget_s')
        self.box = room_to_move(ready)
        self.usual = get('paths.speed_m_s')
        self.pace_wanted = self.pace = 1.0
        self.shift, self.drift = [0.0] * 3, [0.0] * 3
        self.push, self.heard_s = [0.0] * 3, -math.inf
        self.pull = [None] * 3                       # where the mouse or the slider wants it
        self.number = -math.inf
        self.steered = False
        # What it did: (time, time in the plan, shift). Before any steering both times are equal
        self.times, self.past = [0.0], [(0.0, (0.0, 0.0, 0.0))]

    # ---------- what a person wants ----------

    def sliders(self):
        if not self.can_rise:
            return []
        low, high = (self.height + edge for edge in self.box[2])
        height = {'id': 'height', 'name': 'Height', 'unit': 'm', 'min': round(low, 2),
                  'max': round(high, 2), 'step': 0.01, 'value': self.height, 'digits': 2}
        if not self.on_a_path:
            return [height]
        slowest, quickest = setups.limits(self.settings, 'speed')
        return [{'id': 'speed', 'name': 'Speed', 'unit': 'm/s', 'min': slowest, 'max': quickest,
                 'step': 0.01, 'value': self.usual, 'digits': 2}, height]

    def now(self):
        """Where the sliders should stand."""
        if not self.can_rise:
            return {}
        now = {'height': self.height + self.shift[2]}
        return now | {'speed': self.pace_wanted * self.usual} if self.on_a_path else now

    def steer(self, wish, seconds):
        """wish comes from the page, so it can be anything. Strange ones are ignored."""
        number = wish.get('number')
        if not is_number(number) or number < self.number:
            return                                   # an older one that was overtaken
        self.number = number
        push, drag = wish.get('push'), wish.get('drag')
        if is_spot(push, 3):
            most = max(1.0, math.hypot(*push[:2]))   # no faster on a diagonal
            self.push = [push[0] / most, push[1] / most, max(-1.0, min(1.0, push[2]))]
            self.heard_s = seconds
            for axis in range(3):
                if push[axis]:
                    self.pull[axis] = None
        if 'drag' in wish and (drag is None or is_spot(drag, 2)):
            self.pull[:2] = drag or (None, None)
        height = wish.get('height')
        if self.can_rise and 'height' in wish and (height is None or is_number(height)):
            self.pull[2] = None if height is None else height - self.height      # None: let go
        if self.on_a_path and is_number(wish.get('speed')):
            low, high = setups.limits(self.settings, 'speed')
            self.pace_wanted = max(low, min(high, wish['speed'])) / self.usual

    # ---------- moving the target ----------

    def advance(self, seconds):
        """Work out where the target is, up to now. Called once in every step of the flight."""
        while self.times[-1] + STEP_S <= seconds:
            self._move(self.times[-1] + STEP_S)
        keep = bisect.bisect(self.times, seconds - KEEP_S) - 1
        if keep > 200:
            del self.times[:keep], self.past[:keep]

    def _move(self, seconds):
        plan_s, _ = self.past[-1]
        self._change_pace(plan_s)
        plan_s += self.pace * STEP_S
        # Not while it climbs, and still again before it lands.
        free = self.base.climb.seconds <= plan_s < self.base.end_s - self.fastest / self.gently
        if seconds - self.heard_s > self.forget_s:
            self.push = [0.0] * 3
        wanted = [self._wanted(axis) if free else 0.0 for axis in range(3)]
        across = math.hypot(*wanted[:2])
        if across > self.fastest:
            wanted[:2] = [v * self.fastest / across for v in wanted[:2]]
        # Sideways counts as one movement, so a diagonal isn't rougher than a straight line.
        change = [want - have for want, have in zip(wanted, self.drift)]
        most = self.gently * STEP_S
        part = min(1.0, most / (math.hypot(*change[:2]) or 1.0))
        self.drift[0] += change[0] * part
        self.drift[1] += change[1] * part
        self.drift[2] += max(-most, min(most, change[2]))
        for axis, (low, high) in enumerate(self.box):
            there = self.shift[axis] + self.drift[axis] * STEP_S
            self.shift[axis] = max(low, min(high, there))
            if there != self.shift[axis]:
                self.drift[axis] = 0.0
        self.steered |= any(self.shift) or self.pace != 1.0
        self.times.append(seconds)
        self.past.append((plan_s, tuple(self.shift)))

    def _wanted(self, axis):
        """The speed a person wants along x, y or z, slow enough to stop in time."""
        if axis == 2 and not self.can_rise:
            return 0.0
        low, high = self.box[axis]
        here, speed = self.shift[axis], self.push[axis] * self.fastest
        if self.pull[axis] is not None:
            left = max(low, min(high, self.pull[axis])) - here
            speed = math.copysign(min(self.fastest, self._can_stop_in(abs(left))), left)
        edge = high - here if speed > 0 else here - low
        return math.copysign(min(abs(speed), self._can_stop_in(edge)), speed)

    def _can_stop_in(self, distance):
        """The fastest it may go this far from the spot where it has to stand still."""
        brake = SPARE * self.gently
        last = brake / SETTLE_PER_S ** 2             # the last millimeter or so, where it eases in
        if distance < last:
            return SETTLE_PER_S * max(distance, 0.0)
        return math.sqrt(2 * brake * (distance - last / 2))

    def _change_pace(self, plan_s):
        """Fly the path faster or slower. At its ends and turns the plan already speeds up and
        slows down as hard as allowed. So the pace only changes in between, and it's back to
        the planned speed in time for the next turn."""
        on_path = self.on_a_path and self.base.on_path(plan_s)
        steady = self._steady_for(plan_s) if on_path else 0.0
        if not steady:
            return
        wanted = self.pace_wanted
        most = self.gently / self.usual              # how much the pace may change in 1 s
        if wanted > 1.0:
            wanted = min(wanted, math.sqrt(1.0 + 2 * SPARE * most * steady))
        self.pace += max(-most * STEP_S, min(most * STEP_S, wanted - self.pace))

    def _steady_for(self, plan_s):
        """Seconds in the plan until it next speeds up or slows down by itself. 0: it is now."""
        path, gone = self.base.path, plan_s - self.base.path_start_s
        ramp = self.usual / self.gently + 0.05       # and a little more, to keep them apart
        if isinstance(path, LineLaps):
            whole = path.lap_seconds / 2             # one way, with a stop at both ends
            gone %= whole
        else:
            whole = self.base.path_end_s - self.base.path_start_s
        return 0.0 if gone < ramp else max(whole - ramp - gone, 0.0)

    # ---------- what the flight asks. All in seconds after takeoff ----------

    def _at(self, seconds):
        """(time in the plan, shift) at that moment, between what was worked out."""
        after = bisect.bisect(self.times, seconds)
        if after == len(self.times):                 # a moment from now: it keeps going
            plan_s, shift = self.past[-1]
            gone = seconds - self.times[-1]
            return plan_s + gone * self.pace, [s + gone * d for s, d in zip(shift, self.drift)]
        if after == 0:
            return seconds - self.times[0] + self.past[0][0], self.past[0][1]
        share = (seconds - self.times[after - 1]) / (self.times[after] - self.times[after - 1])
        (a, from_), (b, to) = self.past[after - 1], self.past[after]
        return a + (b - a) * share, [p + (q - p) * share for p, q in zip(from_, to)]

    def _from_now(self, plan_s):
        """When the flight gets to that moment of the plan, if nobody changes the speed again."""
        return self.times[-1] + (plan_s - self.past[-1][0]) / self.pace

    @property
    def path_start_s(self):
        return self._from_now(self.base.path_start_s)

    @property
    def path_end_s(self):
        return self._from_now(self.base.path_end_s)

    @property
    def end_s(self):
        return self._from_now(self.base.end_s)

    @property
    def above(self):
        """Where it lands: right under where the person moved it."""
        return tuple(a + s for a, s in zip(self.base.above, self.shift))

    def on_path(self, seconds):
        return self.base.on_path(self._at(seconds)[0])

    def spot(self, seconds):
        plan_s, shift = self._at(seconds)
        return tuple(a + s for a, s in zip(self.base.spot(plan_s), shift))

    def speed(self, seconds, step=0.01):
        a, b = self.spot(seconds - step), self.spot(seconds + step)
        return tuple((q - p) / (2 * step) for p, q in zip(a, b))


def is_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def is_spot(value, size):
    return isinstance(value, list) and len(value) == size and all(map(is_number, value))


def room_to_move(ready):
    """How far the path can be moved: ((lowest, highest) for x, y and z), in meters.

    Every corner of this box passes room_problems(). The limits there are about the farthest
    the drone goes each way, so everything inside the box passes too.
    """
    if ready.free:
        return tuple((low - at, high - at) for (low, high), at in
                     zip(setups.free_box(ready), ready.plan.above))
    most = ready.settings.get('drone_app.steer_limit_m')
    if ready.kind is not Flight:
        return ((-most, most), (-most, most), (0.0, 0.0))
    center, laps = follower_spot(ready.settings), ready.plan.laps
    lowest, highest = setups.limits(ready.settings, 'height')

    def fits(move):
        spot = tuple(c + m for c, m in zip(center, move))
        return lowest - 1e-9 <= spot[2] <= highest + 1e-9 and not room_problems(
            ready.settings, make_plans(ready.settings, {'follower': spot}, laps))

    def reach(axis, way):
        good, bad = 0.0, most + 0.01
        while bad - good > 0.01:                     # halve the gap until it's 1 cm
            middle = (good + bad) / 2
            move = [0.0] * 3
            move[axis] = way * middle
            good, bad = (middle, bad) if fits(move) else (good, middle)
        return good
    box = [[-reach(axis, -1), reach(axis, 1)] for axis in range(3)]
    while not all(fits((x, y, z)) for x in box[0] for y in box[1] for z in box[2]):
        box = [[edge * 0.9 for edge in axis] for axis in box]
    return tuple(map(tuple, box))
