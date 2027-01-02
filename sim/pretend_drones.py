"""Pretend scout and follower. No radio is opened and nothing can fly.

A drone here is a dot with a position and a speed. It has a simple controller,
takes a moment to lean, speeds up when it leans, and wind pushes it. The controller
settings are made up.

To test your own code, give run_gust() a different controller or estimator:

    controller(drone, spot, spot_speed)  ->  wanted (ax, ay, az) in m/s2
    estimator(drone)                     ->  wind speed in m/s

The learning controller isn't written yet, so T4 to T6 use this PID stand-in.
"""

import math

from shared.clocks import ClockMatch
from shared.coordinates import flap_distance_from_x
from shared.warning import GustWarning, arrival_time_ms, pack, scout_front_speed, unpack
from sim.pretend_paths import spot_on_path
from sim.world import DeviceClock

GRAVITY = 9.81          # m/s2
HOVER_MOTOR = 38000     # pretend motor command (0 to 65535) that holds a hover
STEP_US = 10_000        # the pretend drone moves 100 times a second


def pid_stand_in(drone, spot, spot_speed):
    """Pull toward the commanded spot, and slow down as it gets there."""
    get = drone.world.settings.get
    return [get('sim.hold_stiffness') * (s - p) + get('sim.hold_damping') * (sv - v)
            for s, p, sv, v in zip(spot, drone.seen, spot_speed, drone.speed)]


def wind_stand_in(drone):
    """Pretend wind estimate: the true wind plus noise."""
    noise = drone.world.settings.get('sim.wind_estimate_noise_m_s')
    return max(0.0, drone.wind + drone.world.random.gauss(0, noise))


class PretendDrone:
    def __init__(self, world, wall, role, center, moves, controller):
        get = world.settings.get
        self.world, self.wall, self.role = world, wall, role
        self.center, self.moves, self.controller = center, moves, controller
        self.clock = DeviceClock(world, get('sim.%s_clock_start_us' % role),
                                 get('sim.%s_clock_rate' % role),
                                 get('drone_clock.wraps_at_us'), tick_us=1000)
        self.match = ClockMatch(get('drone_clock.wraps_at_us'))   # its clock against shared time
        self.position, self.speed = list(self._spot(0)), [0.0, 0.0, 0.0]
        self.seen = list(self.position)      # what tracking reports
        self.spot = self.position
        self.wind = self.wind_estimate = 0.0
        self.lean = self.wanted_lean = (0.0, 0.0)
        self.air = (0.0, 0.0, 0.0)           # the wind here: downwind, sideways, up
        self.push = [0.0, 0.0, 0.0]
        self.battery_v = get('sim.battery_v')
        self.send_sample = None              # set by run_gust
        world.every(STEP_US, self._step)

    def _spot(self, now_us):
        if not self.moves:
            return self.center
        return spot_on_path(self.world.settings, self.center, now_us / 1e6)

    def shared_ms(self):
        """The time now, as this drone works it out from its own clock."""
        return self.match.to_shared_us(self.clock.now_us()) / 1000

    def extra_push(self):
        """The response to a warning, in m/s2. Zero unless one arrived."""
        return 0.0

    def _step(self):
        get, step = self.world.settings.get, STEP_US / 1e6
        noise = get('sim.position_noise_m')
        self.seen = [p + self.world.random.gauss(0, noise) for p in self.position]
        self.spot = self._spot(self.world.now_us)
        ahead = self._spot(self.world.now_us + STEP_US)
        wanted = list(self.controller(self, self.spot,
                                      [(b - a) / step for a, b in zip(self.spot, ahead)]))
        wanted[0] += self.extra_push()
        # A drone can only push sideways by leaning, so limit the lean.
        most = GRAVITY * math.tan(math.radians(get('sim.max_lean_deg')))
        limited = [max(-most, min(most, a)) for a in wanted]
        self.wanted_lean = tuple(math.degrees(math.atan(a / GRAVITY)) for a in limited[:2])
        # It can't lean at once. It gets there bit by bit.
        part = 1 - math.exp(-STEP_US / 1000 / get('sim.lean_lag_ms'))
        self.lean = tuple(now + part * (goal - now)
                          for now, goal in zip(self.lean, self.wanted_lean))
        self.push = [GRAVITY * math.tan(math.radians(a)) for a in self.lean] + [limited[2]]

        self.air = self.wall.wind_vector(
            flap_distance_from_x(self.world.settings, self.position[0]), *self.position[1:])
        self.wind = self.air[0]
        for i in range(3):
            self.speed[i] += step * (self.push[i]
                                     + get('sim.wind_push_per_s') * (self.air[i] - self.speed[i]))
            self.position[i] += step * self.speed[i]
        self.battery_v -= get('sim.battery_drop_v_per_min') * step / 60
        self.think()
        if self.send_sample:
            self.send_sample(self.sample())

    def think(self):
        """What the scout or the follower does on top of flying."""

    def sample(self):
        """One reading, with the names used in samples.csv. None: not simulated."""
        motor = round(HOVER_MOTOR * (1 + self.push[2] / GRAVITY))
        lean_x, lean_y = self.lean
        wanted_x, wanted_y = self.wanted_lean
        # Signs: + pitch pushes the drone toward +x, + roll pushes it toward -y.
        row = {'drone': self.role, 'sender_time_us': self.clock.now_us(),
               'roll_deg': -lean_y, 'pitch_deg': lean_x, 'yaw_deg': 0.0,
               'command_roll_deg': -wanted_y, 'command_pitch_deg': wanted_x,
               'gyro_x_deg_s': None, 'gyro_y_deg_s': None, 'gyro_z_deg_s': None,
               'acc_x_g': None, 'acc_y_g': None, 'acc_z_g': None,
               'battery_v': self.battery_v, 'wind_estimate_m_s': None}
        for i, axis in enumerate('xyz'):
            row[axis + '_m'] = self.seen[i]
            row['command_%s_m' % axis] = self.spot[i]
            row['v%s_m_s' % axis] = self.speed[i]
        for number in range(1, 5):
            row['motor%d' % number] = motor
        return row


class PretendScout(PretendDrone):
    """Feels a gust, watches it grow for a moment, then warns."""

    def __init__(self, *args, estimator, send_warning):
        super().__init__(*args)
        self.estimator, self.send_warning = estimator, send_warning
        self.gust_number = 0
        self.hit = None          # (shared ms, position) while a gust is blowing
        self.peak = 0.0
        self.warned = False

    def think(self):
        get = self.world.settings.get
        self.wind_estimate = self.estimator(self)
        if not self.send_warning or not self.match.checks:
            return               # this test has no scout warning
        now = self.shared_ms()
        limit = get('warning.detect_above_m_s')
        if self.hit is None:
            if self.wind_estimate > limit:
                self.hit, self.peak, self.warned = (now, tuple(self.seen)), 0.0, False
                self.gust_number += 1
            else:
                return
        self.peak = max(self.peak, self.wind_estimate)
        if not self.warned and now - self.hit[0] >= get('warning.watch_before_sending_ms'):
            self.warned = True
            self._send(now, None)
        if self.wind_estimate < limit / 2:   # half, so noise can't end it early
            if self.warned:
                self._send(now, now - self.hit[0])
            self.hit = None

    def _send(self, now, duration):
        when, where = self.hit
        self.send_warning(pack(GustWarning(self.gust_number, when, now, self.peak,
                                           scout_front_speed(self.world.settings, self.peak),
                                           *where, duration_ms=duration,
                                           is_update=duration is not None)))

    def sample(self):
        return super().sample() | {'wind_estimate_m_s': self.wind_estimate}


class PretendFollower(PretendDrone):
    """Flies its path and leans into the gust if a warning says it's coming.

    Warnings are the only thing it is ever told about a gust.
    """

    def __init__(self, *args, queue, on_release):
        super().__init__(*args)
        self.queue, self.on_release = queue, on_release
        self.warning = None

    def receive_warning(self, data):
        self.queue.put(data, self.world.now_us / 1000)

    def think(self):
        for data in self.queue.take_ready(self.world.now_us / 1000):
            self.warning = unpack(data)
            self.on_release(self.warning,
                            arrival_time_ms(self.world.settings, self.warning, self.seen[0]))

    def extra_push(self):
        if self.warning is None:
            return 0.0
        get = self.world.settings.get
        arrival = arrival_time_ms(self.world.settings, self.warning, self.seen[0])
        if arrival is None:
            return 0.0
        since = self.shared_ms() - (arrival - get('sim.lean_early_ms'))
        if not 0 <= since < get('sim.lean_for_ms'):
            return 0.0
        fading = 1 - since / get('sim.lean_for_ms')
        return -get('sim.lean_strength') * self.warning.strength_m_s * fading
