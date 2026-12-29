"""A pretend fan wall for trying the gust runner. No USB port is opened.

It uses the pretend boards of sim/, plus two things the runner needs: each hub
shows the speed of its own one fan, and cables that can be pulled out.
Its numbers are made up and are never a result.
"""

from shared.coordinates import flap_distance_from_x
from shared.warning import unpack
from rig.boards import ARDUINO, Rig
from rig.patterns import fans_by_pico
from rig.wind_sensor import MPH_IN_M_S, NOT_CONNECTED, sensor_spot
from sim.pretend_boards import PretendArduino, PretendPico
from sim.run_gust import sim_settings   # noqa: F401  (other files get it from here)
from sim.wind import FanWall
from sim.world import Link, World


class PretendWall(FanWall):
    """Every fan speeds up and slows down on its own."""

    def __init__(self, world):
        super().__init__(world)
        self.turns = {fan: (0, 0.0, 0.0) for fan in self.percent}   # (when, from, to) in rpm

    def set_fan(self, row, column, percent):
        if self.percent[row, column] != percent:
            self.turns[row, column] = (self.world.now_us, self.fan_rpm(row, column),
                                       self.world.settings.get('sim.fan_full_rpm') * percent / 100)
        super().set_fan(row, column, percent)

    def fan_rpm(self, row, column):
        when, start, end = self.turns[row, column]
        settle_us = self.world.settings.get('sim.fan_settle_s') * 1e6
        return start + (end - start) * min(1.0, (self.world.now_us - when) / settle_us)

    def running(self):
        return sum(1 for percent in self.percent.values() if percent)


def place(fan):
    """'R1C2' -> (1, 2)"""
    row, column = fan[1:].split('C')
    return int(row), int(column)


class RigArduino(PretendArduino):
    """With a pretend Rev P. wind_sensor can be fine, unplugged, unpowered or stuck."""
    wind_sensor = 'fine'
    sensor_at = None         # (meters from the flaps, y, height), once somebody moved it

    def _wind_counts(self):
        get = self.world.settings.get
        if self.wind_sensor == 'unplugged' or get('wind_sensor.kind') == 'none':
            return NOT_CONNECTED, NOT_CONNECTED
        if self.wind_sensor == 'unpowered':
            return 0, 0
        if self.wind_sensor == 'stuck':
            return round(get('wind_sensor.zero_wind_v') / get('wind_sensor.board_5v_v') * 1023), 180
        if self.sensor_at:
            from_flaps, y, z = self.sensor_at
        else:
            x, y, z = sensor_spot(self.world.settings)
            from_flaps = flap_distance_from_x(self.world.settings, x)
        wind = max(0.0, self.wall.wind_at(from_flaps, z, y)
                   + self.world.random.gauss(0, get('sim.wind_sensor_noise_m_s')))
        # The maker's formula, turned around. 25 C
        volts = (get('wind_sensor.zero_wind_v') + 3.038517 * 25 ** 0.115157 * 0.087288
                 * (wind / MPH_IN_M_S) ** (1 / 3.009364))
        per_volt = 1023 / get('wind_sensor.board_5v_v')
        return round(volts * per_volt), round((0.400 + 25 * 0.0195) * per_volt)

    def _hub_rpms(self):
        return [self.wall.fan_rpm(*place(fan))
                for fan in self.world.settings.get('fans.hub_speed_fans')]

    def _set_fans(self, percent):
        super()._set_fans(percent)
        if self.world.settings.get('fans.speed_from') == 'hubs':
            for fan in self.wall.percent:
                self.wall.set_fan(*fan, self.fan_percent)


class PretendRig:
    """The whole rig: rig (what the runner uses), wall, boards and cables."""

    def __init__(self, settings, strict=True):
        self.settings = settings
        self.world = World(settings, settings.get('run.random_seed'))
        self.wall = PretendWall(self.world)
        self.rig = Rig(settings, self.world, strict)
        self.unplugged = set()
        self.boards = {}
        self._connect(ARDUINO, lambda reply: RigArduino(self.world, self.wall, reply))
        for number, fans in fans_by_pico(settings).items():
            self._connect('pico %d' % number, lambda reply, n=number, f=fans: PretendPico(
                self.world, self.wall, [place(fan) for fan in f], reply, n))
        self.world.run_for(100_000)

    def _connect(self, name, make):
        def from_board(line):
            if name not in self.unplugged:
                self.rig.heard(name, line)

        def to_board(line):
            if name not in self.unplugged:
                cable.send(line)

        self.boards[name] = board = make(from_board)
        cable = Link(self.world, 'usb', board.receive)
        self.rig.attach(name, to_board)

    def flaps_open(self):
        return self.wall.flaps_open(self.world.now_us)


class PretendFlight:
    """Stands in for the drones. Writes down everything the runner tells it."""
    used_for = 'pretend'
    has_drones = True

    def __init__(self, world):
        self.world = world
        self.ready = True
        self.told = []               # (when, what, details)
        self.sent = self.arrived = self.warning = None
        self.radio = Link(world, 'radio', self._warning_arrives)

    def _note(self, what, details=None):
        self.told.append((self.world.now_us, what, details))

    def get_ready(self, gust):
        self._note('get_ready', dict(gust))
        self.delay_ms = gust['added_delay_ms']
        self.sent = self.arrived = self.warning = None
        return True

    def still_ready(self):
        return self.ready

    def send_reference(self, data):
        self._note('send_reference', data)
        self.radio.send(data)

    def _warning_arrives(self, data):
        if self.arrived is None:
            self.arrived, self.warning = self.world.now_us, unpack(data)

    def gust_over(self, gust_number, switch_shared_us):
        self._note('gust_over', (gust_number, switch_shared_us))

    def log_fields(self):
        volts = self.world.settings.get('sim.battery_v')
        return {'scout_battery_v': volts, 'follower_battery_v': volts,
                'warning_arrived_shared_us': self.arrived,
                'warning_released_shared_us': (None if self.arrived is None
                                               else self.arrived + self.delay_ms * 1000)}
