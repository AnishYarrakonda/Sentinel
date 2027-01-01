"""A pretend drone that flies at real speed, and problems to practice with. No radio."""

import time

from flight.pretend import TICK_US, PretendDrone, PretendTime

PROBLEMS = {'': 'None', 'battery': 'Low battery before takeoff', 'place': 'Not on its start spot',
            'turned': 'Turned the wrong way', 'station': 'Base station 2 is blocked',
            'app': 'Landing app is missing', 'push': 'Something pushes it in the air',
            'radio': 'Radio stops in the air'}
IN_THE_AIR_S = 4.0                 # when the last two happen


class RealSpeed(PretendTime):
    """Pretend time that keeps up with the clock on the wall.

    If the computer gets stuck, the drone goes on flying without us, like a real one.
    """

    def __init__(self, seed=1):
        super().__init__(seed)
        self.began = time.monotonic_ns()

    def wall_us(self):
        return (time.monotonic_ns() - self.began) // 1000

    def sleep(self, seconds):
        wait = self.time_us + seconds * 1e6 - self.wall_us()
        if wait > 0:
            time.sleep(wait / 1e6)
        while self.time_us + TICK_US <= self.wall_us():
            self.time_us += TICK_US
            for thing in self.things:
                thing.tick()


class PracticeDrone(PretendDrone):
    """Has one problem, picked on the screen."""

    def __init__(self, world, name, spot, motion, problem=''):
        if problem not in PROBLEMS:
            raise ValueError('there is no practice problem called %r' % problem)
        x, y, z = spot
        super().__init__(world, name, (x + 0.25, y, z) if problem == 'place' else spot,
                         motion=motion)
        self.problem, self.station_2 = problem, self.angle + 1
        if problem == 'battery':
            self.battery_v = 3.92
        elif problem == 'turned':
            self.yaw = 48.0
        elif problem == 'app':
            self.landing = None

    def after(self, seconds):
        """Called all through the flight, with the time since takeoff."""
        late = seconds - IN_THE_AIR_S
        if self.problem == 'push':
            self.push = [0.0, 6.0 if 0 < late < 1 else 0.0, 0.0]
        elif self.problem == 'radio' and late > 0:
            self.radio = False

    def _reading(self):
        if self.problem != 'station' or (self.time.now_us() // 100_000) % 10 < 3:
            self.station_2 = self.angle + 1
        return super()._reading() | {'angles': (self.angle, self.station_2)}
