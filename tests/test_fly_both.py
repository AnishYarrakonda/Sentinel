"""Tests drones/fly_both.py with pretend drones.

No radio is opened, so this can't move a real drone. The pretend drones keep a
height, a position and a battery level, and a pretend clock makes a 30 second
flight take well under a second.

Run it from the main folder of the repo:

    uv run --with cflib python -m unittest discover -s tests -v
"""

import csv
import io
import os
import sys
import tempfile
import time as real_time
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'drones'))

import fly_both  # noqa: E402
from cflib.crazyflie import Crazyflie  # noqa: E402
from cflib.crazyflie.high_level_commander import HighLevelCommander  # noqa: E402
from cflib.crazyflie.supervisor import Supervisor  # noqa: E402
from cflib.utils.callbacks import Caller  # noqa: E402
from cflib.utils.power_switch import PowerSwitch  # noqa: E402


class World:
    """The pretend clock, the pretend keyboard and both pretend drones."""

    def __init__(self):
        self.now = 1000.0
        self.keys = []          # what the person types: (when it is allowed, text)
        self.drones = {address: PretendDrone(self) for address in fly_both.DRONES.values()}
        self.one, self.two = self.drones.values()

    def time(self):
        return self.now

    def sleep(self, seconds):
        if self.now > 1600:
            raise AssertionError('the script is still running after 10 pretend minutes')
        end = self.now + seconds
        while self.now < end - 1e-9:
            self.now += min(0.05, end - self.now)
            for drone in self.drones.values():
                drone.tick()
        real_time.sleep(0.0002)   # lets the script's connecting thread run

    def key_ready(self):
        return bool(self.keys) and self.keys[0][0]()

    def select(self, _read, _write, _error, timeout):
        if not self.key_ready():
            self.sleep(timeout)
        return ([sys.stdin] if self.key_ready() else [], [], [])

    def readline(self):
        return self.keys.pop(0)[1]


class PretendDrone:
    def __init__(self, world):
        self.world = world
        self.battery = 4.1
        self.flow_deck = 1
        self.drift_speed = 0.0      # in x, in meters per second, while flying
        self.drift_speed_y = 0.0
        self.broken_in_air = None   # a reading that turns into NaN once it is up
        self.restarts = -1          # the first restart() below is just the setup
        self.silent_in_air = False  # stops sending readings once it is up
        self.takeoffs = 0
        self.landed_normally = False
        self.cut_at = None
        self.highest = 0.0
        self.restart()

    def restart(self):
        self.restarts += 1
        self.x = self.y = self.z = 0.0
        self.flying = False
        self.target = 0.0
        self.climb = 0.0
        self.watchdog = None
        self.params = {'deck.bcFlow2': str(self.flow_deck), fly_both.MARK: '0'}
        self.link = False
        self.logs = []

    def tick(self):
        now = self.world.now
        if self.watchdog is not None and now - self.watchdog > 1.0:
            self.cut()              # the real drone does this by itself
        if self.flying:
            step = self.climb * 0.05
            self.z = min(self.target, self.z + step) if step > 0 else max(self.target, self.z + step)
            self.x += self.drift_speed * 0.05
            self.y += self.drift_speed_y * 0.05
            self.highest = max(self.highest, self.z)
        if not self.link or (self.silent_in_air and self.z > 0.3):
            return
        for log in self.logs:
            values = {'stateEstimate.x': self.x, 'stateEstimate.y': self.y,
                      'stateEstimate.z': self.z, 'pm.vbat': self.battery}
            if self.broken_in_air and self.z > 0.3:
                values[self.broken_in_air] = float('nan')
            log.data_received_cb.call(now, {n: values.get(n, 0) for n in log.names}, log)

    def cut(self):
        if self.flying:
            self.cut_at = self.world.now
        self.flying = False
        self.z = 0.0

    # The commands fly_both.py sends
    def takeoff(self, height, seconds):
        self.takeoffs += 1
        self.flying, self.target, self.climb = True, height, height / seconds

    def land(self, height, seconds):
        self.target, self.climb = height, -(self.z - height) / seconds

    def stop(self):
        self.landed_normally = self.flying and self.z < 0.05
        self.flying = False

    def send_emergency_stop(self):
        self.cut()

    def send_emergency_stop_watchdog(self):
        self.watchdog = self.world.now


class PretendLog:
    def __init__(self, name, period_in_ms):
        self.names = []
        self.data_received_cb = Caller()

    def add_variable(self, name, _kind):
        self.names.append(name)

    def start(self):
        self.drone.logs.append(self)


class PretendConnection:
    """Stands in for SyncCrazyflie."""

    def __init__(self, drone):
        self.drone = drone

        def get_value(which):
            if not drone.link:
                raise KeyError(which)
            return drone.params[which]

        def set_value(which, value):
            if not drone.link:
                raise KeyError(which)
            drone.params[which] = value

        self.cf = types.SimpleNamespace(
            link_statistics=mock.Mock(),
            param=types.SimpleNamespace(get_value=get_value, set_value=set_value),
            log=types.SimpleNamespace(add_config=lambda log: setattr(log, 'drone', drone)),
            supervisor=drone,
            high_level_commander=drone,
            close_link=self.close,
        )

    def open_link(self):
        self.drone.link = True

    def close(self):
        self.drone.link = False
        self.drone.logs = []

    def is_link_open(self):
        return self.drone.link

    def is_params_updated(self):
        return self.drone.link


class FlyBothTest(unittest.TestCase):

    def setUp(self):
        self.world = World()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.csv_file = os.path.join(folder.name, 'flights.csv')
        drones = self.world.drones

        def pretend_switch(address):
            return types.SimpleNamespace(stm_power_down=lambda: None,
                                         stm_power_up=drones[address].restart,
                                         close=lambda: None)

        clock = types.SimpleNamespace(time=self.world.time, sleep=self.world.sleep,
                                      strftime=real_time.strftime)
        for target, name, value in (
                (fly_both, 'time', clock),
                (fly_both, 'select', types.SimpleNamespace(select=self.world.select)),
                (fly_both, 'SyncCrazyflie', lambda address, cf: PretendConnection(drones[address])),
                (fly_both, 'Crazyflie', mock.Mock()),
                (fly_both, 'LogConfig', PretendLog),
                (fly_both, 'PowerSwitch', pretend_switch),
                (fly_both, 'LOG_FILE', os.path.join(folder.name, 'log.txt')),
                (fly_both, 'FLIGHT_FILE', self.csv_file),
                (fly_both.cflib.crtp, 'init_drivers', lambda: None),
                (sys, 'stdin', types.SimpleNamespace(readline=self.world.readline)),
                (sys, 'argv', ['fly_both.py', 'quick'])):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def type(self, text, when=lambda: True):
        self.world.keys.append((when, text))

    def type_at_prompt(self, text):
        """Type once the script asks 'Type go'."""
        self.type(text, lambda: self.screen.getvalue().endswith('(or q to quit): '))

    def run_script(self):
        self.screen = io.StringIO()
        with redirect_stdout(self.screen):
            fly_both.main()
        return self.screen.getvalue()

    def assert_never_flew(self):
        self.assertEqual([self.world.one.takeoffs, self.world.two.takeoffs], [0, 0])

    def assert_both_cut(self):
        for drone in (self.world.one, self.world.two):
            self.assertEqual(drone.takeoffs, 1)
            self.assertIsNotNone(drone.cut_at)
            self.assertFalse(drone.landed_normally)
        # Same moment, so it was the script and not the drone's own 1 second timer.
        self.assertAlmostEqual(self.world.one.cut_at, self.world.two.cut_at, places=2)

    def test_normal_flight(self):
        self.type_at_prompt('go\n')
        self.type_at_prompt('q\n')
        text = self.run_script()
        self.assertIn('DONE! Both landed.', text)
        for drone in (self.world.one, self.world.two):
            self.assertEqual(drone.takeoffs, 1)
            self.assertAlmostEqual(drone.highest, fly_both.HEIGHT, places=2)
            self.assertTrue(drone.landed_normally)
            self.assertIsNone(drone.cut_at)
        with open(self.csv_file, newline='') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual({row['drone'] for row in rows}, set(fly_both.DRONES))

    def test_nothing_flies_without_go(self):
        for answer in ('q\n', '\n', 'go go\n', ''):   # '' means the keyboard closed
            with self.subTest(answer=answer):
                self.type_at_prompt(answer)
                self.run_script()
                self.assert_never_flew()

    def test_enter_cuts_both(self):
        self.type_at_prompt('go\n')
        self.type('\n', lambda: self.world.one.z > 0.4)
        self.assertIn('MOTORS CUT: You pressed ENTER', self.run_script())
        self.assert_both_cut()

    def test_drift_cuts_both(self):
        self.world.two.drift_speed = 0.2
        self.type_at_prompt('go\n')
        self.assertIn('MOTORS CUT: Drone 2 drifted too far', self.run_script())
        self.assert_both_cut()

    def test_lost_readings_cut_both(self):
        self.world.two.silent_in_air = True
        self.type_at_prompt('go\n')
        self.assertIn('MOTORS CUT: Drone 2 stopped sending readings', self.run_script())
        self.assert_both_cut()

    def test_diagonal_drift_cuts_both(self):
        # 0.42 m in x and 0.42 m in y is 0.6 m away, though neither is over 0.5 m.
        self.world.two.drift_speed = self.world.two.drift_speed_y = 0.06
        self.type_at_prompt('go\n')
        self.assertIn('MOTORS CUT: Drone 2 drifted too far', self.run_script())
        self.assert_both_cut()

    def test_broken_position_cuts_both(self):
        for reading in ('stateEstimate.x', 'stateEstimate.y', 'stateEstimate.z'):
            with self.subTest(reading=reading):
                self.setUp()
                self.world.two.broken_in_air = reading
                self.type_at_prompt('go\n')
                self.assertIn('MOTORS CUT: Drone 2 sent a broken position reading',
                              self.run_script())
                self.assert_both_cut()

    def test_no_restart_after_a_cut(self):
        # Someone may be reaching for a drone, and a restart can twitch the props.
        self.world.two.drift_speed = 0.2
        self.type_at_prompt('go\n')
        self.assertIn('Stopping here. Check both drones', self.run_script())
        self.assertEqual([self.world.one.restarts, self.world.two.restarts], [1, 1])

    def test_broken_battery_reading_does_not_fly(self):
        self.world.two.battery = float('nan')
        self.assertIn('Drone 2: battery too low', self.run_script())
        self.assert_never_flew()

    def test_low_battery_does_not_fly(self):
        self.world.two.battery = 4.05   # just under the team's 4.1 V limit
        self.assertIn('Drone 2: battery too low', self.run_script())
        self.assert_never_flew()

    def test_missing_flow_deck_does_not_fly(self):
        self.world.one.flow_deck = 0
        self.assertIn('Drone 1: Flow deck not found', self.run_script())
        self.assert_never_flew()

    def test_drone_that_restarts_itself_does_not_fly(self):
        # Drone 2 loses power for a moment while the script is listening.
        normal_sleep = self.world.sleep

        def sleep(seconds):
            normal_sleep(seconds)
            if self.world.two.params[fly_both.MARK] == '77':
                self.world.two.restart()

        fly_both.time.sleep = sleep
        self.assertIn('Drone 2 RESTARTED BY ITSELF', self.run_script())
        self.assert_never_flew()

    def test_real_cflib_has_the_commands_we_use(self):
        # The pretend drones would hide a command that cflib renamed.
        for owner, names in (
                (Supervisor, ('send_emergency_stop', 'send_emergency_stop_watchdog')),
                (HighLevelCommander, ('takeoff', 'land', 'stop')),
                (PowerSwitch, ('stm_power_down', 'stm_power_up', 'close')),
                (fly_both.radiodriver, ('set_retries_before_disconnect',)),
                (Crazyflie, ('close_link',))):
            for name in names:
                self.assertTrue(callable(getattr(owner, name, None)), name)


if __name__ == '__main__':
    unittest.main()
