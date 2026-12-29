"""Pretend drones for testing. No radio is opened and nothing can fly.

PretendDrone has the same functions as RadioDrone. It copies the parts of the real
firmware that matter for safety: the standard position controller (with the real
gains, so it trails behind a moving spot like the real one), leveling out after 0.5 s
without commands, and cutting its motors after 2 s. It also runs a copy of our own
landing code (pretend_landing.py), unless a test takes that away.

With motion=settings it also takes a moment to lean, slides when it can only stay level, and
falls like a thrown thing when its motors stop. Without, those three are left out, which
keeps the safety tests simple.

How wind and radio behave is made up. This tests code. It is never a result.
"""

import math
import random
from collections import deque

from flight.pretend_landing import PretendLanding
from warning.packets import STILL_HERE

TICK_US = 2_000
STEP_US = 10_000               # it moves and sends a reading 100 times a second
GRAVITY = 9.81
POSITION_KP, SPEED_KP = 2.0, 25.0     # the firmware's own gains
MAX_TILT = 20.0                       # and its tilt limit
SWEEP_US = 20_000                     # a base station beam passes about 50 times a second


class PretendTime:
    def __init__(self, seed=1):
        self.time_us = 0
        self.random = random.Random(seed)
        self.things = []           # everything with a tick()

    def now_us(self):
        return self.time_us

    def sleep(self, seconds):
        for _ in range(max(1, round(seconds * 1e6 / TICK_US))):
            self.time_us += TICK_US
            for thing in self.things:
                thing.tick()


class WorldTime:
    """The same as PretendTime, but following the clock of sim/world.py, so pretend
    drones can fly in front of the pretend fan wall."""

    def __init__(self, world):
        self.world, self.random, self.things = world, world.random, []
        world.every(TICK_US, self._tick)

    def _tick(self):
        for thing in self.things:
            thing.tick()

    def now_us(self):
        return self.world.now_us

    def sleep(self, seconds):
        self.world.run_for(seconds * 1e6)


class PretendDrone:
    def __init__(self, time, name, spot, clock_start_us=5_000_000, clock_rate=1.00002,
                 delay_ms=(2, 5), app=None, motion=None):
        self.time, self.name = time, name
        self.position, self.speed = list(spot), [0.0, 0.0, 0.0]
        self.clock_start_us, self.clock_rate = clock_start_us, clock_rate
        self.delay_ms = delay_ms
        self.app = app                 # the pretend warning app, see warning/pretend_app.py
        self.readings, self.packets, self.echoes = deque(), deque(), deque()
        self.battery_v, self.battery_drop = 4.15, 0.002      # volts, and volts per second
        self.wind = lambda position: (0.0, 0.0, 0.0)          # along x, y and z, in m/s
        self.wind_estimate = None      # what its wind app would say. None: no such app
        self.settings_on_board = {}    # for read_setting()
        self.yaw = 0.0
        self.deck, self.kp = True, POSITION_KP
        # Things a test can break
        self.radio = True              # False: nothing gets through either way
        self.link_open = True
        self.silent = self.blind = False
        self.broken = ()               # readings that turn into NaN
        self.push = [0.0, 0.0, 0.0]    # an extra push nobody planned, in m/s2
        self.stuck_us = 0              # how long a send blocks when the radio is lost
        # What it's doing
        self.mode, self.aim = 'off', None
        self.locked = self.flipped = False
        self.heard_us = None
        self.priority = 0              # whose commands count, see landing.c
        self.landing = PretendLanding(self)    # None: a drone without our app
        self.modes = []
        self.dropped_from = None       # how high it was when its motors stopped in the air
        self.landed_softly = None
        self.highest = 0.0
        self.tilt = self.wanted_tilt = (0.0, 0.0)
        self.realistic = motion is not None
        self.lag_s, self.wind_push, self.slides = 0.0, 0.3, (0.0, 0.0)
        if motion:
            self.lag_s = motion.get('sim.lean_lag_ms') / 1000
            self.wind_push = motion.get('sim.wind_push_per_s')
            way = random.Random(name).uniform(0, 2 * math.pi)     # nobody knows which way
            error = motion.get('sim.level_error_deg')
            self.slides = (error * math.cos(way), error * math.sin(way))
        self.angle = 0.1
        self.on_the_way = []           # (when it arrives, what happens)
        self._last_arrival = {'up': 0, 'down': 0}
        time.things.append(self)
        if app:
            app.drone = self

    # ---------- radio ----------

    def clock_us(self):
        time_us = int(self.clock_start_us + self.time.now_us() * self.clock_rate)
        return time_us - time_us % 1000       # the real one counts in whole milliseconds

    def _carry(self, way, action):
        """Deliver something after a radio delay, in order."""
        when = self.time.now_us() + 1000 * self.time.random.uniform(*self.delay_ms)
        when = max(when, self._last_arrival[way])
        self._last_arrival[way] = when
        self.on_the_way.append((when, action))

    def _up(self, action):
        if not self.link_open:
            return False
        if not self.radio:
            if self.stuck_us:
                self.time.sleep(self.stuck_us / 1e6)
            return False
        self._carry('up', action)
        return True

    def send_up_to_computer(self, data):
        """Used by the pretend warning app."""
        if self.radio:
            self._carry('down', lambda: self.packets.append((self.time.now_us(), data)))

    # ---------- the same functions as RadioDrone ----------

    def facts(self):
        return {'lighthouse_deck': self.deck, 'controller': 1.0, 'estimator': 2.0,
                'position_kp': self.kp}

    def read_setting(self, name):
        return float(self.settings_on_board[name])

    def is_open(self):
        return self.link_open

    def fly_to(self, spot):
        return self._up(lambda: self._command('position', tuple(spot)))

    def come_down_level(self, height):
        return self._up(lambda: self._command('level', height))

    def stop_motors(self):
        return self._up(lambda: self._command('off', None))

    def cut(self):
        return self._up(self._lock)

    def send_packet(self, data):
        return self._up(lambda: self._to_app(data))

    def ping(self):
        sent = self.time.now_us()
        return self._up(lambda: self._carry(
            'down', lambda: self.echoes.append(self.time.now_us() - sent)))

    # ---------- the pretend firmware ----------

    def _to_app(self, data):
        if data[:1] == STILL_HERE:
            if self.landing:
                self.landing.hear(data)
        elif self.app:
            self.app.hear_computer(data)

    def _command(self, mode, aim, priority=2):
        if priority < self.priority:
            return
        self.priority, self.heard_us = priority, self.time.now_us()
        if self.locked or self.flipped:
            return
        if mode == 'off':
            self._stop()
        self._set(mode)
        self.aim = aim

    def _set(self, mode):
        if mode != self.mode:
            self.mode = mode
            self.modes.append(mode)

    def _stop(self):
        if self.mode != 'off':
            height = self.position[2]
            if height > 0.10:
                self.dropped_from = height
            elif self.landed_softly is None:
                self.landed_softly = True
        self._set('off')

    def _lock(self):
        self._stop()
        self.locked = True

    # What pretend_landing.py needs
    def clock_ms(self):
        return self.clock_us() // 1000

    def where(self):
        broken = [math.nan if axis + '_m' in self.broken else 0.0 for axis in 'xyz']
        return tuple(p + b for p, b in zip(self.position, broken))

    def is_flying(self):
        return self.mode != 'off' and not self.locked and not self.flipped

    def idle_ms(self):
        return (self.time.now_us() - self.heard_us) // 1000

    def fly(self, mode, aim, priority):
        self._command(mode, aim, priority)

    def lock(self):
        self._lock()

    def answer(self, data):
        self.send_up_to_computer(data)

    def flip(self):
        self.flipped = True
        self._stop()

    def tick(self):
        now = self.time.now_us()
        due = [action for when, action in self.on_the_way if when <= now]
        self.on_the_way = [item for item in self.on_the_way if item[0] > now]
        for action in due:
            action()
        if self.app:
            self.app.tick()
        if self.landing:
            self.landing.step()
        if now % STEP_US:
            return
        if self.mode != 'off':
            if now - self.heard_us > 500_000 and self.mode == 'position':
                self.aim, self.mode = self.aim[2], 'level'
                self.modes.append('level')
            if now - self.heard_us > 2_000_000:
                self._lock()
        self._move(STEP_US / 1e6)
        if now % SWEEP_US == 0 and not self.blind:
            self.angle = 0.1 + self.time.random.random() / 1000
        if self.radio and self.link_open and not self.silent:
            reading = self._reading()
            self._carry('down', lambda: self.readings.append((self.time.now_us(), reading)))

    def _move(self, step):
        if self.mode == 'off':
            self.tilt = self.wanted_tilt = (0.0, 0.0)
            if self.realistic and self.position[2] > 0:
                self._fall(step)
                return
            self.speed = [0.0, 0.0, 0.0]
            self.position[2] = max(0.0, self.position[2] - 3.0 * step)
            return
        self.battery_v -= self.battery_drop * step
        tilt = [0.0, 0.0]
        if self.mode == 'position':
            for i in range(2):
                wanted = max(-1.0, min(1.0, self.kp * (self.aim[i] - self.position[i])))
                tilt[i] = max(-MAX_TILT, min(MAX_TILT, SPEED_KP * (wanted - self.speed[i])))
            height = self.aim[2]
        else:
            height = self.aim
            tilt = self.slides
        self.wanted_tilt = tuple(tilt)
        part = 1 - math.exp(-step / self.lag_s) if self.lag_s else 1.0
        self.tilt = tuple(now + part * (goal - now)
                          for now, goal in zip(self.tilt, self.wanted_tilt))
        climb = max(-1.0, min(1.0, self.kp * (height - self.position[2])))
        push = [GRAVITY * math.tan(math.radians(t)) for t in self.tilt]
        push.append(10.0 * (climb - self.speed[2]))
        wind = self.wind(self.position)
        for i in range(3):
            self.speed[i] += step * (push[i] + self.push[i]
                                     + self.wind_push * (wind[i] - self.speed[i]))
            self.position[i] += step * self.speed[i]
        if self.position[2] <= 0.0:
            self.position[2], self.speed = 0.0, [0.0, 0.0, 0.0]
        self.highest = max(self.highest, self.position[2])

    def _fall(self, step):
        """Its motors are off in the air: it keeps its sideways speed and drops."""
        wind = self.wind(self.position)
        for i in range(3):
            pull = -GRAVITY if i == 2 else 0.0
            self.speed[i] += step * (pull + self.wind_push * (wind[i] - self.speed[i]))
            self.position[i] += step * self.speed[i]
        if self.position[2] <= 0.0:
            self.position[2], self.speed = 0.0, [0.0, 0.0, 0.0]

    def _reading(self):
        noise = self.time.random.gauss
        flags = (0b01000000 if self.locked else 0) | (0b10100000 if self.flipped else 0)
        reading = {
            'sender_time_us': self.clock_us(),
            'x_m': self.position[0] + noise(0, 0.001), 'y_m': self.position[1] + noise(0, 0.001),
            'z_m': self.position[2] + noise(0, 0.001),
            'vx_m_s': self.speed[0], 'vy_m_s': self.speed[1], 'vz_m_s': self.speed[2],
            # + pitch pushes toward +x, + roll pushes toward -y, as in our logs
            'roll_deg': -self.tilt[1], 'pitch_deg': self.tilt[0], 'yaw_deg': self.yaw,
            'command_roll_deg': -self.wanted_tilt[1], 'command_pitch_deg': self.wanted_tilt[0],
            'gyro_x_deg_s': 0.0, 'gyro_y_deg_s': 0.0, 'gyro_z_deg_s': 0.0,
            'acc_x_g': 0.0, 'acc_y_g': 0.0, 'acc_z_g': 1.0,
            'motor1': 0, 'motor2': 0, 'motor3': 0, 'motor4': 0,
            'battery_v': self.battery_v, 'flags': flags, 'angles': (self.angle, self.angle + 1)}
        if self.wind_estimate is not None:
            reading['wind_estimate_m_s'] = self.wind_estimate
        for name in self.broken:
            reading[name] = math.nan
        return reading
