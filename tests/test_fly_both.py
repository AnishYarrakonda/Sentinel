"""Tests drones/fly_both.py with pretend drones.

No radio is opened, so this can't move a real drone. The pretend drones keep a
height, a position and a battery level, and a pretend clock makes a 30 second
flight take well under a second.

Run it from the main folder of the repo:

    uv run --with cflib python -m unittest discover -s tests -v
"""

import csv
import io
import itertools
import os
import shutil
import signal
import sys
import tempfile
import time as real_time
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path[:0] = [os.path.join(os.path.dirname(__file__), '..', 'drones'),
                os.path.join(os.path.dirname(__file__), '..')]

import fly_both  # noqa: E402
from cflib.crazyflie import Crazyflie  # noqa: E402
from cflib.crazyflie.commander import Commander  # noqa: E402
from cflib.crazyflie.high_level_commander import HighLevelCommander  # noqa: E402
from cflib.crazyflie.supervisor import Supervisor  # noqa: E402
from cflib.utils.callbacks import Caller  # noqa: E402
from cflib.utils.power_switch import PowerSwitch  # noqa: E402
from flight.pretend_landing import PretendLanding  # noqa: E402
import shared.settings  # noqa: E402
from shared.settings import load  # noqa: E402
from warning import packets  # noqa: E402


# Made-up spots for the pretend drones. Nobody has decided the real ones.
SPOTS = {'Drone 1': [0.0, 0.0], 'Drone 2': [0.5, -1.0]}


def spot_settings(**changes):
    """The real settings, with the start spots filled in and confirmed."""
    spots = {**SPOTS, 'confirmed': True, **changes}
    return load().changed({'start_spots.' + name: value for name, value in spots.items()})


def good_signal(now, blocked_ms=0):
    """5 seconds of readings that hear both stations, except for the last moment."""
    times = range(0, 5001, 20)
    return {'angles': [(1000 * ms, (min(ms, 5000 - blocked_ms) / 1000,) * 2) for ms in times],
            'angles_time': now, 'listen_s': 5}


class World:
    """The pretend clock, the pretend keyboard and both pretend drones."""

    def __init__(self):
        self.now = 1000.0
        self.keys = []          # what the person types: (when it is allowed, text)
        self.drones = {address: PretendDrone(self) for address in fly_both.DRONES.values()}
        self.one, self.two = self.drones.values()
        if len(self.drones) == 2:       # someone put each one on its own spot
            self.one.spot, self.two.spot = SPOTS.values()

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
        self.lighthouse_deck = 1
        self.heard = (1.0, 1.0)     # how often each base station gets through
        self.angles = [1.0, 2.0]
        self.sends_angles = True
        self.spot = (0.0, 0.0)      # where it stands, in its own readings
        self.drift_speed = 0.0      # in x, in meters per second, while flying
        self.drift_speed_y = 0.0
        self.climb_speed = 0.0      # goes up by itself, ignoring its commands
        self.broken_in_air = None   # a reading that turns into NaN once it is up
        self.restarts = -1          # the first restart() below is just the setup
        self.silent_in_air = False  # stops sending readings once it is up
        self.happens_at = {}        # {seconds after takeoff: what happens}
        self.has_app = True         # our landing app
        self.make_app = PretendLanding      # a copy of landing.c, or the real one
        self.yaw = 0.0
        self.link_patience = 2.5    # cflib gives up on the radio after this long
        self.app_answers = True
        self.app_acts = True        # False: it answers, but never lands the drone
        self.app_stopped = False    # True: it does nothing, but its last reading still arrives
        self.takeoffs = 0
        self.highest = 0.0
        self.fastest_drop = 0.0
        self.restart()

    def restart(self):
        self.restarts += 1
        self.x, self.y = self.spot
        self.z = 0.0
        self.mode = 'off'           # off, up (or hovering), landing or level
        self.modes = []             # every mode it has been in
        self.locked = False         # an emergency stop lasts until a restart
        self.stopped_at = None      # when its motors stopped, and how high it was
        self.stopped_height = None
        self.took_off_at = None
        self.target = 0.0
        self.climb = 0.0
        self.flags = 0
        self.priority = 1           # whose commands count. 1: takeoff and land, 3: our app
        self.thrust_at = None       # when its motors last ran
        self.packet_received = Caller()
        self.app = self.make_app(self) if self.has_app else None
        self.params = {'deck.bcFlow2': str(self.flow_deck), fly_both.MARK: '0',
                       'deck.bcLighthouse4': str(self.lighthouse_deck)}
        self.link = False
        self.radio = True           # False: nothing gets through, either way
        self.radio_lost_at = None
        self.stuck = []             # a message waiting for the radio (room for 1)
        self.logs = []
        self.silent = self.broken = False

    def tick(self):
        now = self.world.now
        if self.took_off_at is not None:
            for when in [w for w in self.happens_at if now - self.took_off_at >= w]:
                self.happens_at.pop(when)()
        if self.radio and self.stuck:
            self.stuck.pop()()
        if not self.radio and now - self.radio_lost_at > self.link_patience:
            self.link = False       # cflib gives up on the radio
        if self.app and self.app_acts and not self.app_stopped:
            self.app.step()
        if self.mode != 'off':
            self.thrust_at = now
            self.move()
        if self.silent_in_air and self.z > 0.3:
            self.silent = True      # and it stays silent
        if not self.link or not self.radio or self.silent:
            return
        ms = round(now * 1000)
        for n, share in enumerate(self.heard):
            if (ms // 100 * 37 % 100) / 100 < share:    # the same pattern every time
                self.angles[n] += 0.001
        for log in self.logs:
            if log.names == list(fly_both.ANGLES) and not self.sends_angles:
                continue
            values = {'stateEstimate.x': self.x, 'stateEstimate.y': self.y,
                      'stateEstimate.z': self.z, 'pm.vbat': self.battery,
                      'supervisor.info': self.flags | (0b01000000 if self.locked else 0),
                      'landing.doing': self.app.doing if self.app else 0,
                      **dict(zip(fly_both.ANGLES, self.angles))}
            if self.broken_in_air and self.z > 0.3:
                self.broken = True
            if self.broken:
                values[self.broken_in_air] = float('nan')
            log.data_received_cb.call(ms, {n: values.get(n, 0) for n in log.names}, log)

    def move(self):
        before = self.z
        if self.mode == 'app':      # trails the height it's given by half a second
            self.z += (self.target - self.z) * 2 * 0.05
            self.fastest_drop = max(self.fastest_drop, (before - self.z) / 0.05)
            return
        step = self.climb * 0.05
        if step > 0 and self.z <= self.target:
            self.z = min(self.target, self.z + step)
        else:                       # too high, or landing: come down
            self.z = max(self.target, self.z - (abs(step) if step < 0 else 0.02))
        if self.climb_speed:
            self.z = before + self.climb_speed * 0.05
        self.x += self.drift_speed * 0.05
        self.y += self.drift_speed_y * 0.05
        if (self.broken and self.mode != 'level'
                and self.broken_in_air in ('stateEstimate.x', 'stateEstimate.y')):
            self.x += 2.0 * 0.05    # the real controller tilts all the way over
        self.highest = max(self.highest, self.z)
        self.fastest_drop = max(self.fastest_drop, (before - self.z) / 0.05)
        if self.mode == 'landing' and self.world.now >= self.land_ends:
            self.motors_off()       # the real drone does this by itself too

    def lose_radio(self):
        self.radio, self.radio_lost_at = False, self.world.now

    def get_radio_back(self):
        self.radio = True

    def flip(self):
        self.flags = 0b10100000     # tumbled and crashed: it stops its own motors
        self.motors_off()

    def fall_to_floor(self):
        self.z = self.target = 0.0  # on the floor, motors still on

    def motors_off(self):
        if self.mode != 'off':
            self.stopped_at, self.stopped_height = self.world.now, self.z
        self.mode = 'off'
        self.z = 0.0

    def cut(self):
        self.motors_off()
        self.locked = True

    def set_mode(self, mode):
        self.mode = mode
        self.modes.append(mode)

    def hear(self, command):
        """A message from the script. Works like cflib when the radio is lost."""
        if self.radio:
            command()
        elif not self.stuck:
            self.stuck.append(command)
        else:
            self.world.sleep(2)     # cflib waits this long, then gives up
            self.link = False

    # What the copy of our landing app needs
    def clock_ms(self):
        return round(self.world.now * 1000)

    def where(self):
        return self.x, self.y, self.z

    def is_flying(self):
        """The real one stays true for 2 seconds after the motors stop."""
        return (not self.locked and not self.flags and self.thrust_at is not None
                and self.world.now - self.thrust_at < 2)

    def idle_ms(self):
        return 0                    # takeoff and land keep commanding from inside the drone

    def fly(self, mode, aim, priority):
        if priority < self.priority or self.locked or self.flags:
            return
        self.priority = priority
        if mode == 'off':
            self.motors_off()
            return
        if self.mode != 'app':
            self.set_mode('app')
        self.target = aim[2] if mode == 'position' else aim

    def lock(self):
        self.cut()

    def answer(self, data):
        if self.app_answers and self.radio and self.link and not self.silent:
            self.packet_received.call(data)

    def send_packet(self, data):
        self.hear(lambda: self.app and not self.app_stopped and self.app.hear(data))

    # The commands fly_both.py sends
    def takeoff(self, height, seconds):
        self.hear(lambda: self.do_takeoff(height, seconds))

    def do_takeoff(self, height, seconds):
        if self.locked or self.priority > 1:
            return
        self.takeoffs += 1
        self.took_off_at = self.world.now
        self.set_mode('up')
        self.target, self.climb = height, height / seconds

    def land(self, height, seconds):
        self.hear(lambda: self.do_land(height, seconds))

    def do_land(self, height, seconds):
        if self.priority > 1:
            return
        # A second land command on the floor would start the real motors again.
        assert self.mode != 'off' or self.locked or self.flags, 'told to land on the floor'
        if self.mode in ('off', 'landing'):
            return
        self.set_mode('landing')
        self.land_ends = self.world.now + seconds
        self.target, self.climb = height, -(self.z - height) / seconds

    def send_zdistance_setpoint(self, roll, pitch, yawrate, zdistance):
        def level():
            if not self.locked and self.priority <= 2:
                self.priority = 2
                assert (roll, pitch, yawrate) == (0, 0, 0)
                if self.mode != 'level':
                    self.set_mode('level')
                self.target, self.climb = zdistance, 1.0 if zdistance > self.z else -1.0
        self.hear(level)

    def stop(self):
        self.hear(lambda: self.priority <= 2 and self.motors_off())

    send_stop_setpoint = stop

    def send_emergency_stop(self):
        self.hear(self.cut)

    def send_emergency_stop_watchdog(self):
        raise AssertionError('after the first one, a drone that loses its radio drops')


class PretendLog:
    def __init__(self, name, period_in_ms):
        self.names = []
        self.data_received_cb = Caller()

    def add_variable(self, name, _kind):
        self.names.append(name)
        sizes = {'float': 4, 'uint8_t': 1}
        self.size = getattr(self, 'size', 0) + sizes.get(_kind, 2)
        assert self.size <= 26, 'too much for one radio message'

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
            commander=drone,
            appchannel=drone,
            link=types.SimpleNamespace(
                out_queue=types.SimpleNamespace(full=lambda: bool(drone.stuck))),
            close_link=self.close,
        )

    def open_link(self):
        self.drone.link = True

    def close(self):
        # cflib says "no thrust" when it closes, which drops a drone that is still up.
        if self.drone.link and self.drone.radio and self.drone.priority < 3:
            self.drone.motors_off()
        self.drone.link = False
        self.drone.logs = []

    def is_link_open(self):
        return self.drone.link

    def is_params_updated(self):
        return self.drone.link


class KeyboardTest(unittest.TestCase):
    """The real reading code, on a pretend Terminal window."""

    def press(self, text):
        ours, theirs = os.openpty()
        self.addCleanup(os.close, ours)
        window = open(theirs)
        self.addCleanup(window.close)
        os.write(ours, text)
        with mock.patch.object(sys, 'stdin', window), redirect_stdout(io.StringIO()), \
                mock.patch.object(fly_both, 'LOG_FILE', os.devnull):
            self.assertEqual(sys.stdin.readline(), 'go\n')     # how the program reads go
            keys = {'enters': 0, 'ctrl_c': 0, 'said': False, 'gone': False}
            for _ in range(3):
                fly_both.watch_keyboard(keys)
        return keys

    def test_one_enter_is_counted_once(self):
        keys = self.press(b'go\n\n')
        self.assertEqual((keys['enters'], keys['gone']), (1, False))

    def test_ctrl_d_lands_but_two_enters_still_cut(self):
        with self.assertRaisesRegex(fly_both.StopNow, 'twice'):
            self.press(b'go\n\x04\n\n')
        keys = self.press(b'go\n\x04')
        self.assertEqual((keys['enters'], keys['gone']), (0, True))

    def test_a_closed_window_counts_as_a_lost_keyboard(self):
        ours, theirs = os.openpty()
        with open(theirs) as window, mock.patch.object(sys, 'stdin', window):
            os.close(ours)
            self.assertEqual(fly_both.typed(), '')

    def test_two_quick_enters_are_both_seen(self):
        with self.assertRaisesRegex(fly_both.StopNow, 'twice'):
            self.press(b'go\n\n\n')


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
                (fly_both, 'typed', self.world.readline),
                (shared.settings, 'load', spot_settings),
                (sys, 'argv', ['fly_both.py', 'quick'])):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def type(self, text, when=lambda: True):
        self.world.keys.append((when, text))

    def ctrl_c(self, when):
        """A real Ctrl+C signal, sent once when() is true."""
        def look():
            if when():
                self.world.keys.pop(0)
                signal.raise_signal(signal.SIGINT)
            return False
        self.world.keys.append((look, None))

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
            self.assertTrue(drone.locked)
            self.assertGreater(drone.stopped_height, 0.1)
        # Same moment, so it was the script and not the drone's own 1 second timer.
        self.assertAlmostEqual(self.world.one.stopped_at, self.world.two.stopped_at, places=2)

    def assert_landed(self, drone, how='landing'):
        """It came down slowly, and its motors stopped on the floor."""
        self.assertEqual(drone.modes, ['up', how])
        self.assertEqual(drone.mode, 'off')
        self.assertLess(drone.stopped_height, 0.02)
        self.assertLess(drone.fastest_drop, 1.01 if how == 'level' else 0.4)

    def assert_stopped_early(self, text):
        self.assertIn('STOPPED EARLY', text)
        self.assertIn('Stopping here. Check both drones', text)
        self.assertNotIn('DONE!', text)
        for drone in (self.world.one, self.world.two):
            self.assertEqual(drone.restarts, 1)     # a restart can twitch the props
            self.assertEqual(drone.mode, 'off')

    def fly_with(self, **settings):
        """Fly once with Drone 2 set up to have a problem."""
        for name, value in settings.items():
            setattr(self.world.two, name, value)
        self.type_at_prompt('go\n')
        return self.run_script()

    def test_normal_flight(self):
        self.type_at_prompt('go\n')
        self.type_at_prompt('q\n')
        flights = []
        for drone in (self.world.one, self.world.two):
            restart = drone.restart
            drone.restart = lambda d=drone, r=restart: (
                flights.append((list(d.modes), d.stopped_height, d.locked)), r())
        text = self.run_script()
        self.assertIn('DONE! Both landed.', text)
        self.assertNotIn('PROBLEM', text)
        self.assertEqual([f[0] for f in flights[-2:]], [['up', 'landing']] * 2)
        for _, height, _ in flights[-2:]:
            self.assertLess(height, 0.02)
        for drone in (self.world.one, self.world.two):
            self.assertEqual(drone.takeoffs, 1)
            self.assertAlmostEqual(drone.highest, fly_both.HEIGHT, places=2)
            self.assertLess(drone.fastest_drop, 0.4)
        with open(self.csv_file, newline='') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual({row['drone'] for row in rows}, set(fly_both.DRONES))

    def test_nothing_flies_without_go(self):
        for answer in ('q\n', '\n', 'go go\n', ''):   # '' means the keyboard closed
            with self.subTest(answer=answer):
                self.type_at_prompt(answer)
                self.run_script()
                self.assert_never_flew()

    def test_one_enter_lands_both(self):
        self.type_at_prompt('go\n')
        self.type('\n', lambda: self.world.one.z > 0.4)
        text = self.run_script()
        self.assertIn('You pressed ENTER. Landing both.', text)
        self.assertNotIn('MOTORS CUT', text)
        self.assert_stopped_early(text)
        for drone in (self.world.one, self.world.two):
            self.assert_landed(drone)

    def test_one_ctrl_c_lands_both(self):
        before = signal.getsignal(signal.SIGINT)
        self.type_at_prompt('go\n')
        self.ctrl_c(lambda: self.world.one.z > 0.4)
        text = self.run_script()
        self.assertIn('You pressed Ctrl+C. Landing both.', text)
        self.assertNotIn('MOTORS CUT', text)
        self.assert_stopped_early(text)
        self.assertIs(signal.getsignal(signal.SIGINT), before)      # back to normal
        for drone in (self.world.one, self.world.two):
            self.assert_landed(drone)

    def test_a_second_press_cuts_both_whichever_keys(self):
        for keys in (('C', 'C'), ('C', 'ENTER'), ('ENTER', 'C')):
            for gap in (0, 1.0):
                with self.subTest(keys=keys, gap=gap):
                    self.setUp()
                    first = []

                    def up():
                        if self.world.one.z > 0.4 and not first:
                            first.append(self.world.now)
                        return bool(first)
                    self.type_at_prompt('go\n')
                    for key, when in zip(keys, (
                            up, lambda: self.world.now >= first[0] + gap)):
                        self.ctrl_c(when) if key == 'C' else self.type('\n', when)
                    self.assertIn('MOTORS CUT: You pressed ENTER or Ctrl+C twice',
                                  self.run_script())
                    self.assert_both_cut()
                    self.assertLess(self.world.one.stopped_at - first[0], gap + 0.3)

    def test_ctrl_c_after_go_stops_the_takeoff(self):
        self.type_at_prompt('go\n')
        self.ctrl_c(lambda: True)
        self.run_script()
        self.assert_never_flew()

    def test_ctrl_c_on_the_floor_still_stops_the_program(self):
        # Python's usual Ctrl+C, even if the tests were started in the background.
        old = signal.signal(signal.SIGINT, signal.default_int_handler)
        self.addCleanup(signal.signal, signal.SIGINT, old)
        self.ctrl_c(lambda: self.screen.getvalue().endswith('(or q to quit): '))
        self.assertIn('Stopped.', self.run_script())
        self.assert_never_flew()

    def test_two_enters_cut_both_however_far_apart(self):
        for gap in (0, 0.3, 1.0):
            with self.subTest(gap=gap):
                self.setUp()
                first = []
                self.type_at_prompt('go\n')
                self.type('\n', lambda: self.world.one.z > 0.4 and (
                    first or first.append(self.world.now) or True))
                self.type('\n', lambda: self.world.now >= first[0] + gap)
                self.assertIn('MOTORS CUT: You pressed ENTER or Ctrl+C twice', self.run_script())
                self.assert_both_cut()
                self.assertLess(self.world.one.stopped_at - first[0], gap + 0.3)

    def test_two_enters_that_arrive_together_cut_both(self):
        self.type_at_prompt('go\n')
        self.type('\n\n', lambda: self.world.one.z > 0.4)
        self.assertIn('MOTORS CUT: You pressed ENTER or Ctrl+C twice', self.run_script())
        self.assert_both_cut()

    def test_enter_during_a_landing_that_already_started(self):
        for presses in (1, 2):
            with self.subTest(presses=presses):
                self.setUp()
                self.world.two.drift_speed = 0.1
                self.type_at_prompt('go\n')
                for _ in range(presses):
                    self.type('\n', lambda: self.world.one.mode == 'landing')
                text = self.run_script()
                self.assertIn('PROBLEM: Drone 2 drifted too far', text)
                if presses == 1:
                    self.assertNotIn('MOTORS CUT', text)
                    self.assert_landed(self.world.one)
                    self.assert_landed(self.world.two)
                else:
                    self.assertIn('MOTORS CUT: You pressed ENTER or Ctrl+C twice', text)
                    self.assert_both_cut()

    def test_enter_after_go_stops_the_takeoff(self):
        self.type_at_prompt('go\n')
        self.type('\n')
        self.run_script()
        self.assert_never_flew()

    def test_lost_keyboard_lands_both(self):
        self.type_at_prompt('go\n')
        self.type('', lambda: self.world.one.z > 0.4)
        text = self.run_script()
        self.assertIn('the keyboard is gone', text)
        self.assert_stopped_early(text)
        for drone in (self.world.one, self.world.two):
            self.assert_landed(drone)

    def test_enter_still_works_with_a_lost_radio(self):
        self.world.two.happens_at = {3: self.world.two.lose_radio}
        self.type_at_prompt('go\n')
        pressed = []
        self.type('\n\n', lambda: not self.world.two.radio and (
            pressed or pressed.append(self.world.now) or True))
        self.run_script()
        self.assertTrue(self.world.one.locked)
        self.assertLess(self.world.one.stopped_at - pressed[0], 0.3)

    def test_drift_lands_both(self):
        text = self.fly_with(drift_speed=0.1)
        self.assertIn('PROBLEM: Drone 2 drifted too far', text)
        self.assert_stopped_early(text)
        for drone in (self.world.one, self.world.two):
            self.assert_landed(drone)

    def test_diagonal_drift_lands_both(self):
        # 0.22 m in x and 0.22 m in y is 0.31 m away, though neither is over 0.3 m.
        text = self.fly_with(drift_speed=0.05, drift_speed_y=0.05)
        self.assertIn('PROBLEM: Drone 2 drifted too far', text)
        self.assert_landed(self.world.one)
        self.assert_landed(self.world.two)

    def test_drift_during_the_normal_landing_still_lands(self):
        # What happened on 27 Dec. It should finish landing, then stop the program.
        text = self.fly_with(drift_speed=0.04)
        self.assertIn('Landing...\nPROBLEM: Drone 2 drifted too far', text)
        self.assert_stopped_early(text)
        self.assert_landed(self.world.two)

    def test_drone_that_keeps_drifting_is_cut_and_the_other_lands(self):
        text = self.fly_with(drift_speed=1.0)
        self.assertIn('PROBLEM: Drone 2 kept drifting away', text)
        self.assert_stopped_early(text)
        self.assertGreater(self.world.two.stopped_height, 0.02)
        self.assert_landed(self.world.one)

    def test_too_high_lands_both(self):
        two = self.world.two

        def jump():
            two.z = 1.2

        text = self.fly_with(happens_at={3: jump})
        self.assertIn('PROBLEM: Drone 2 went too high', text)
        self.assert_stopped_early(text)
        self.assertLess(two.stopped_height, 0.02)

    def test_drone_that_keeps_going_up_is_cut_and_the_other_lands(self):
        text = self.fly_with(climb_speed=0.5)
        self.assertIn('PROBLEM: Drone 2 kept going up', text)
        self.assertLess(self.world.two.stopped_height, 1.8)
        self.assert_landed(self.world.one)

    def test_broken_sideways_position_comes_down_level(self):
        for reading in ('stateEstimate.x', 'stateEstimate.y'):
            with self.subTest(reading=reading):
                self.setUp()
                text = self.fly_with(broken_in_air=reading)
                self.assertIn('PROBLEM: Drone 2 does not know its sideways position', text)
                self.assert_stopped_early(text)
                self.assert_landed(self.world.two, how='level')
                self.assertLess(abs(self.world.two.x - self.world.two.spot[0]), 0.5)
                self.assert_landed(self.world.one)

    def test_broken_height_or_tilt_is_cut_and_the_other_lands(self):
        for reading in ('stateEstimate.z', 'stabilizer.roll', 'stabilizer.pitch'):
            with self.subTest(reading=reading):
                self.setUp()
                text = self.fly_with(broken_in_air=reading)
                self.assertIn('PROBLEM: Drone 2 does not know its height or tilt', text)
                self.assert_stopped_early(text)
                self.assertTrue(self.world.two.locked)
                self.assert_landed(self.world.one)

    def test_lost_readings_land_both(self):
        # The drone still hears us, it just isn't answering.
        text = self.fly_with(silent_in_air=True)
        self.assertIn('PROBLEM: Drone 2 stopped sending readings', text)
        self.assertIn('Drone 1 landed, Drone 2 should be down, but we lost touch', text)
        self.assert_stopped_early(text)
        self.assert_landed(self.world.one)
        self.assert_landed(self.world.two)

    def assert_landed_by_itself(self, drone):
        self.assertEqual(drone.modes[-1], 'app')
        self.assertEqual(drone.mode, 'off')
        self.assertLess(drone.stopped_height, 0.1)
        self.assertLess(drone.fastest_drop, 0.4)

    def test_lost_radio_lands_by_itself_and_so_does_the_other(self):
        two = self.world.two
        text = self.fly_with(happens_at={3: two.lose_radio})
        self.assertIn('Drone 2 stopped sending readings', text)
        self.assertIn("Drone 2 lost its radio link, so it can't hear us, not even ENTER", text)
        self.assertIn('Drone 1 landed, Drone 2 should be down, but we lost touch', text)
        self.assert_stopped_early(text)
        self.assert_landed_by_itself(two)
        self.assertAlmostEqual(two.stopped_at - two.radio_lost_at, 1 + 0.5 / 0.25 + 0.5, delta=0.6)
        self.assertTrue(two.locked)
        self.assert_landed(self.world.one)

    @unittest.skipUnless(shutil.which('gcc'), 'needs a C compiler')
    def test_the_real_landing_code_lands_it_too(self):
        from tests.test_landing import RealLanding, build
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        library = build(folder.name)
        two = self.world.two
        text = self.fly_with(make_app=lambda drone: RealLanding(library, drone),
                             happens_at={3: two.lose_radio, 4.5: two.get_radio_back})
        self.assertIsInstance(two.app, RealLanding)
        self.assertIn('Drone 2 did not hear us for a while, so it is landing by itself', text)
        self.assert_landed_by_itself(two)
        self.assert_landed(self.world.one)

    def test_radio_back_while_it_lands_by_itself_does_not_drop_it(self):
        # Our lock at the end would reach it again, so it has to wait for the landing.
        for patience, back in itertools.product((2.5, 60), (4.1, 4.5, 5, 5.3, 5.6, 6, 7, 8)):
            with self.subTest(patience=patience, back=back):
                self.setUp()
                two = self.world.two
                two.link_patience = patience
                text = self.fly_with(happens_at={3: two.lose_radio, back: two.get_radio_back})
                self.assert_landed_by_itself(two)
                self.assertTrue(two.locked)
                self.assertIn('Drone 2 should be down, but we lost touch', text)
                self.assert_landed(self.world.one)

    def test_lost_radio_at_any_moment_never_drops_it(self):
        for lost in (0.1, 0.5, 1, 2, 5, 6.4, 6.6, 7, 7.5, 8, 8.5):
            for gone in (0.5, 0.9, 1.1, 2, 3, 100):
                with self.subTest(lost=lost, gone=gone):
                    self.setUp()
                    two = self.world.two
                    self.type_at_prompt('q\n')
                    self.world.keys.insert(0, (lambda: self.screen.getvalue().endswith(
                        '(or q to quit): '), 'go\n'))
                    two.happens_at = {lost: two.lose_radio, lost + gone: two.get_radio_back}
                    self.run_script()
                    self.assertEqual(two.mode, 'off')
                    self.assertLess(two.stopped_height or 0.0, 0.1)
                    self.assertLess(two.fastest_drop, 0.45)

    def test_a_frozen_computer_lands_both(self):
        """The program gets stuck in the air, so nothing is sent for a while."""
        for stuck in (1.5, 3, 10):
            with self.subTest(stuck=stuck):
                self.setUp()
                one, frozen = self.world.one, []

                def freeze():
                    if one.z > 0.4 and not frozen:
                        frozen.append(1)
                        self.world.sleep(stuck)
                    return False
                self.type_at_prompt('go\n')
                self.type('', freeze)
                text = self.run_script()
                self.assertIn('by itself', text)
                for drone in (one, self.world.two):
                    self.assert_landed_by_itself(drone)

    def test_a_press_while_one_lands_by_itself(self):
        for presses in (1, 2):
            with self.subTest(presses=presses):
                self.setUp()
                two = self.world.two
                two.happens_at = {3: two.lose_radio, 4.5: two.get_radio_back}
                self.type_at_prompt('go\n')
                for _ in range(presses):
                    self.type('\n', lambda: two.radio and two.mode == 'app' and two.z < 0.4)
                text = self.run_script()
                if presses == 1:
                    self.assertNotIn('MOTORS CUT', text)
                    self.assert_landed_by_itself(two)
                else:
                    self.assertIn('MOTORS CUT: You pressed ENTER or Ctrl+C twice', text)
                    self.assertTrue(two.locked)
                    self.assertGreater(two.stopped_height, 0.1)

    def test_never_flies_without_our_landing_app(self):
        for broken in ('has_app', 'app_answers'):
            with self.subTest(broken=broken):
                self.setUp()
                setattr(self.world.two, broken, False)
                text = self.run_script()
                self.assertIn('no good answer from our landing app on Drone 2', text)
                self.assertIn('NOTHING WILL FLY', text)
                self.assert_never_flew()

    def test_app_that_stops_right_after_go_stops_the_takeoff(self):
        normal = fly_both.zero_position
        calls = []

        def zero(drones, infos):
            normal(drones, infos)
            calls.append(1)
            if len(calls) == 2:          # the one right after go
                self.world.two.app = None
        with mock.patch.object(fly_both, 'zero_position', zero):
            self.type_at_prompt('go\n')
            text = self.run_script()
        self.assertIn('our landing app on Drone 2 is not answering. Not taking off', text)
        self.assert_never_flew()

    def stop_app(self, drone):
        drone.app_stopped = True
        self.app_stopped_at = self.world.now

    def test_app_that_stops_in_the_air_lands_both(self):
        # During the climb and during the hover. Its last reading, "watching", keeps coming.
        for when in (0.5, 3):
            with self.subTest(when=when):
                self.setUp()
                one, two = self.world.one, self.world.two
                landed_at = []
                do_land = one.do_land
                one.do_land = lambda *a: (landed_at.append(self.world.now), do_land(*a))
                text = self.fly_with(happens_at={when: lambda: self.stop_app(two)})
                self.assertIn('PROBLEM: Drone 2 has a landing app that stopped answering', text)
                self.assertNotIn('Drone 1 has', text)
                self.assertEqual(two.app.doing, packets.WATCHING)
                self.assert_stopped_early(text)
                self.assertIn('Drone 1 landed, Drone 2 landed', text)
                self.assertAlmostEqual(landed_at[0] - self.app_stopped_at, 1.1, delta=0.4)
                for drone in (one, two):
                    self.assert_landed(drone)
                    self.assertTrue(drone.locked)

    def test_app_that_stops_during_the_landing_still_lands(self):
        two = self.world.two
        text = self.fly_with(happens_at={7: lambda: self.stop_app(two)})
        self.assertIn('Landing...\nPROBLEM: Drone 2 has a landing app that stopped', text)
        self.assert_stopped_early(text)
        self.assert_landed(two)

    def test_enter_twice_still_cuts_after_an_app_stops(self):
        two = self.world.two
        two.happens_at = {3: lambda: self.stop_app(two)}
        self.type_at_prompt('go\n')
        self.type('\n\n', lambda: two.mode == 'landing')
        self.assertIn('MOTORS CUT: You pressed ENTER or Ctrl+C twice', self.run_script())
        self.assert_both_cut()

    def test_a_few_missing_answers_change_nothing(self):
        two = self.world.two
        two.happens_at = {3: lambda: setattr(two, 'app_answers', False),
                          3.7: lambda: setattr(two, 'app_answers', True)}
        self.type_at_prompt('go\n')
        self.type_at_prompt('q\n')
        text = self.run_script()
        self.assertIn('DONE! Both landed.', text)
        self.assertNotIn('PROBLEM', text)

    def test_app_that_stops_right_after_the_checks_keeps_both_down(self):
        normal_say = fly_both.say

        def say(text):
            normal_say(text)
            if text.startswith('TAKING OFF'):
                self.stop_app(self.world.two)

        with mock.patch.object(fly_both, 'say', say):
            text = self.fly_with()
        self.assertIn('our landing app on Drone 2 is not answering. Not taking off', text)
        self.assert_never_flew()

    def test_our_own_delay_is_not_blamed_on_the_app(self):
        now = self.world.now
        info = {'asked_time': None, 'told_time': now - 5}
        self.assertFalse(fly_both.app_silent(info))      # asked nothing for 5 seconds
        info['asked_time'] = now - 0.9
        self.assertFalse(fly_both.app_silent(info))
        info['asked_time'] = now - 1.1
        self.assertTrue(fly_both.app_silent(info))

    def test_still_here_is_what_the_flight_folder_sends(self):
        self.assertEqual(fly_both.STILL_HERE, packets.still_here(load()))

    def test_a_short_radio_gap_changes_nothing(self):
        two = self.world.two
        two.happens_at = {3: two.lose_radio, 3.6: two.get_radio_back}
        self.type_at_prompt('q\n')
        self.world.keys.insert(0, (lambda: self.screen.getvalue().endswith(
            '(or q to quit): '), 'go\n'))
        modes, restart = [], two.restart
        two.restart = lambda: (modes.append(list(two.modes)), restart())
        text = self.run_script()
        self.assertIn('DONE! Both landed.', text)
        self.assertNotIn('PROBLEM', text)
        self.assertEqual(modes[-1], ['up', 'landing'])

    def test_radio_lost_at_any_moment(self):
        for when in [n / 4 for n in range(0, 38)]:
            with self.subTest(when=when):
                self.setUp()
                two = self.world.two
                two.happens_at = {when: two.lose_radio}
                self.type_at_prompt('go\n')
                self.type_at_prompt('q\n')
                self.run_script()
                self.assertEqual(self.world.one.mode, 'off')
                if when < 8.5:
                    self.assert_landed(self.world.one)

    def test_flipped_drone_stops_and_the_other_lands(self):
        text = self.fly_with(happens_at={3: self.world.two.flip})
        self.assertIn('PROBLEM: Drone 2 flipped or crashed', text)
        self.assert_stopped_early(text)
        self.assertTrue(self.world.two.locked)
        self.assert_landed(self.world.one)

    def test_drone_on_the_floor_stops_spinning(self):
        two = self.world.two
        text = self.fly_with(happens_at={3: two.fall_to_floor})
        self.assertIn('PROBLEM: Drone 2 is on the floor with its motors on', text)
        self.assertLess(two.stopped_at - two.took_off_at, 3.3)
        self.assertEqual(two.modes, ['up'])
        self.assert_landed(self.world.one)

    def test_problem_before_takeoff_keeps_both_down(self):
        normal_say = fly_both.say

        def say(text):
            normal_say(text)
            if text.startswith('TAKING OFF'):
                self.world.two.flags = 0b100000

        with mock.patch.object(fly_both, 'say', say):
            self.assert_stopped_early(self.fly_with())
        self.assert_never_flew()

    def test_motors_are_locked_after_an_early_landing(self):
        # Someone may be reaching for a drone, so nothing may spin again.
        self.fly_with(drift_speed=0.1)
        self.assertTrue(self.world.one.locked and self.world.two.locked)

    def test_every_drone_has_to_be_near_its_own_spot(self):
        # docs/lost-radio-test.md says this for one drone, which starts on X 1. That's zero.
        link = PretendConnection(self.world.two)
        link.open_link()
        for spot, (off_x, off_y, ok) in itertools.product(
                ((0.0, 0.0), (0.5, -1.0)),
                ((0.19, -0.19, True), (0.21, 0, False), (0, -0.21, False),
                 (float('nan'), 0, False))):
            with self.subTest(spot=spot, off=(off_x, off_y)):
                info = {'got_data': True, 'time': self.world.now, 'battery': 4.1,
                        'x': spot[0] + off_x, 'y': spot[1] + off_y, 'z': 0.0, 'spot': spot,
                        **good_signal(self.world.now)}
                found = fly_both.problems_before_flight(link, info)
                self.assertEqual(len(found), 0 if ok else 1)
                self.assertTrue(ok or found[0].startswith('position is off'))

    def refuse(self, *words):
        """It says why, and nothing flies."""
        text = self.run_script()
        for part in ('NOTHING WILL FLY', *words):
            self.assertIn(part, text)
        self.assertNotIn('Type go', text)
        self.assert_never_flew()

    def refuse_settings(self, settings, *words):
        """It stops before it even restarts a drone, because that can twitch the props."""
        with mock.patch.object(shared.settings, 'load', lambda: settings):
            self.refuse(*words)
        self.assertEqual([self.world.one.restarts, self.world.two.restarts], [0, 0])

    def test_two_drones_wait_for_a_person_to_pick_the_spots(self):
        # Change this test when a person has picked and confirmed the real spots.
        self.refuse_settings(load(), 'start_spots.Drone 1 is not known yet')
        self.assertIs(load().get('start_spots.confirmed'), False)

    def test_bad_start_spots_stop_it(self):
        nan = float('nan')
        for changes, words in (
                ({'Drone 2': 'unknown: not picked'}, 'start_spots.Drone 2 is not known yet'),
                ({'confirmed': False}, 'nobody has confirmed the start spots'),
                ({'confirmed': 'yes'}, 'nobody has confirmed the start spots'),
                ({'Drone 2': [0.0, 0.0]}, '0.00 m apart, and need 0.74 m'),
                ({'Drone 2': [0.73, 0.0]}, 'the start spots in shared/settings.toml are too close'),
                ({'Drone 2': [nan, 2.0]}, 'two numbers'), ({'Drone 2': [1.0]}, 'two numbers'),
                ({'Drone 2': 1.0}, 'two numbers'), ({'Drone 2': ['1', '2']}, 'two numbers')):
            with self.subTest(changes=changes):
                self.setUp()
                self.refuse_settings(spot_settings(**changes), words)

    def test_the_gap_follows_the_drift_limit(self):
        self.assertAlmostEqual(fly_both.start_spots()[1], 2 * 0.3 + 0.092 * 2 ** 0.5 + 0.01)
        with mock.patch.object(fly_both, 'MAX_DRIFT', 0.6):
            with self.assertRaisesRegex(fly_both.Problem, 'need 1.34 m'):
                fly_both.start_spots()

    def test_swapped_drones_do_not_fly(self):
        one, two = self.world.one, self.world.two
        one.spot, two.spot = two.spot, one.spot
        self.refuse('Drone 1: position is off', 'Drone 2: position is off')

    def test_a_drone_on_the_wrong_spot_does_not_fly(self):
        self.world.two.spot = (0.5, -0.75)
        self.refuse('Drone 2: position is off', 'its start spot is x 0.50 m, y -1.00 m')

    def test_drones_that_really_sit_too_close_do_not_fly(self):
        # Each one is within 0.2 m of its own spot, but they lean toward each other.
        settings = spot_settings(**{'Drone 2': [0.8, 0.0]})
        self.world.one.spot, self.world.two.spot = (0.1, 0.0), (0.7, 0.0)
        with mock.patch.object(shared.settings, 'load', lambda: settings):
            self.refuse('the drones are too close together', '0.60 m apart')

    def test_two_drones_need_their_lighthouse_decks(self):
        # Without it, the one on X 1 would read zero wherever it stands.
        self.world.one.lighthouse_deck = 0
        self.refuse('Drone 1: Lighthouse deck not found')

    def test_a_drone_that_hardly_hears_a_station_does_not_fly(self):
        for heard, number in (((1.0, 0.2), 2), ((0.0, 1.0), 1)):
            for name in fly_both.DRONES:
                with self.subTest(heard=heard, name=name):
                    self.setUp()
                    self.world.drones[fly_both.DRONES[name]].heard = heard
                    self.refuse('%s: base station %d is heard only' % (name, number))

    def test_a_drone_that_hears_nothing_reads_zero_and_still_does_not_fly(self):
        # Its spot is zero too, so the position check alone would let it pass.
        self.assertEqual(self.world.one.spot, [0.0, 0.0])
        self.world.one.heard = (0.0, 0.0)
        self.refuse('Drone 1: base station 1 is heard only 0%', 'both base stations')
        self.assertNotIn('position is off', self.screen.getvalue())

    def test_a_so_so_station_is_said_but_flies(self):
        self.world.two.heard = (1.0, 0.64)
        self.type_at_prompt('go\n')
        self.type_at_prompt('q\n')
        text = self.run_script()
        self.assertIn('CAREFUL: Drone 2: base station 2 is heard only', text)
        self.assertIn('DONE!', text)

    def test_stations_lost_while_it_waits_for_go_do_not_fly(self):
        def block():
            if self.screen.getvalue().endswith('(or q to quit): '):
                self.world.two.heard = (0.0, 0.0)
                return True
            return False
        self.type('go\n', block)
        self.type_at_prompt('q\n')
        self.assertIn('both base stations are gone right now', self.run_script())
        self.assert_never_flew()

    def test_a_short_block_right_before_takeoff_counts(self):
        # Both stations were fine, then went quiet for the last moment of a 5 second look.
        for blocked_ms, words in ((200, []), (400, ['both base stations are gone right now'])):
            with self.subTest(blocked_ms=blocked_ms):
                info = good_signal(self.world.now, blocked_ms)
                self.assertEqual(fly_both.station_problems(info), (words, []))

    def test_no_base_station_readings_do_not_fly(self):
        self.world.two.sends_angles = False
        self.refuse('Drone 2: not sending base station readings')

    def block(self, drone):
        """Something gets between a drone and both base stations."""
        drone.heard = (0.0, 0.0)
        self.blocked_at = self.world.now

    def unblock(self, drone, jump=0.0):
        """The stations are back, and its position may jump to where it really is."""
        drone.heard = (1.0, 1.0)
        drone.x += jump
        self.back_while = drone.mode

    def test_stations_lost_in_the_air_land_both(self):
        # During the climb, the hover and the normal landing. Either drone.
        for name, when in itertools.product(fly_both.DRONES, (0.5, 3, 7)):
            with self.subTest(name=name, when=when):
                self.setUp()
                lost = self.world.drones[fly_both.DRONES[name]]
                other, = (d for d in self.world.drones.values() if d is not lost)
                seen = []
                set_mode = lost.set_mode
                lost.set_mode = lambda mode: (seen.append((mode, self.world.now)), set_mode(mode))
                lost.happens_at = {when: lambda: self.block(lost)}
                text = self.fly_with()
                self.assertIn('PROBLEM: %s lost both base stations' % name, text)
                self.assertNotIn('MOTORS CUT', text)
                self.assert_stopped_early(text)
                self.assertIn('Drone 1 landed, Drone 2 landed', text)
                level_at = dict(seen)['level']
                self.assertAlmostEqual(level_at - self.blocked_at, 0.6, delta=0.15)
                self.assertEqual(lost.modes, ['up'] + ['landing'] * (when == 7) + ['level'])
                self.assertLess(lost.stopped_height, 0.02)
                self.assert_landed(other)

    def test_stations_back_during_the_landing_still_finish_it(self):
        # Even if its position jumps past the limits that land it (0.3 m) or cut it (1.0 m).
        for back, jump in itertools.product((3.8, 4.5, 5.5), (0.0, 0.5, 3.0)):
            with self.subTest(back=back, jump=jump):
                self.setUp()
                two = self.world.two
                text = self.fly_with(happens_at={3: lambda: self.block(two),
                                                 back: lambda: self.unblock(two, jump)})
                self.assertEqual(self.back_while, 'level')
                self.assertIn('PROBLEM: Drone 2 lost both base stations', text)
                self.assertNotIn('drift', text.split('STOPPED EARLY')[0].split('TAKING OFF')[1])
                self.assert_stopped_early(text)
                self.assert_landed(two, how='level')
                self.assert_landed(self.world.one)

    def test_both_drones_lose_the_stations(self):
        one, two = self.world.one, self.world.two
        one.happens_at = {3: lambda: self.block(one)}
        text = self.fly_with(happens_at={3.2: lambda: self.block(two)})
        self.assert_stopped_early(text)
        self.assertNotIn('MOTORS CUT', text)
        for drone in (one, two):
            self.assertEqual(drone.modes[-1], 'level')
            self.assertLess(drone.stopped_height, 0.02)

    def test_a_short_block_or_one_lost_station_flies_on(self):
        two = self.world.two
        for what in ({3: lambda: self.block(two), 3.4: lambda: self.unblock(two)},
                     {3: lambda: setattr(two, 'heard', (1.0, 0.0))}):
            with self.subTest(what=what):
                self.setUp()
                two = self.world.two
                two.happens_at = dict(what)
                self.type_at_prompt('go\n')
                self.type_at_prompt('q\n')
                text = self.run_script()
                self.assertIn('DONE! Both landed.', text)
                self.assertNotIn('PROBLEM', text)

    def test_enter_twice_still_cuts_after_the_stations_are_lost(self):
        for press in ('ENTER', 'C'):
            with self.subTest(press=press):
                self.setUp()
                two = self.world.two
                two.happens_at = {3: lambda: self.block(two)}
                self.type_at_prompt('go\n')
                for _ in range(2):
                    if press == 'C':
                        self.ctrl_c(lambda: two.mode == 'level')
                    else:
                        self.type('\n', lambda: two.mode == 'level')
                self.assertIn('MOTORS CUT: You pressed ENTER or Ctrl+C twice', self.run_script())
                self.assert_both_cut()

    def test_base_station_readings_that_stop_in_the_air_land_both(self):
        two = self.world.two
        text = self.fly_with(happens_at={3: lambda: setattr(two, 'sends_angles', False)})
        self.assertIn('PROBLEM: Drone 2 stopped sending base station readings', text)
        self.assert_stopped_early(text)
        for drone in (self.world.one, two):
            self.assert_landed(drone)

    def test_a_drone_moved_while_it_waits_for_go_does_not_fly(self):
        def move():
            if self.screen.getvalue().endswith('(or q to quit): '):
                self.world.two.x += 0.3
                return True
            return False
        self.type('go\n', move)
        self.type_at_prompt('q\n')
        self.assertIn('Drone 2: position is off', self.run_script())
        self.assert_never_flew()

    def test_one_drone_alone_needs_no_spots_or_deck(self):
        name = 'Drone 2'
        self.world.two.lighthouse_deck = 0
        self.world.two.heard = (0.0, 0.0)
        with mock.patch.object(shared.settings, 'load', side_effect=AssertionError), \
                mock.patch.object(fly_both, 'DRONES', {name: fly_both.DRONES[name]}):
            self.assertEqual(fly_both.start_spots(), ({name: (0.0, 0.0)}, 0.0))
            self.world.two.spot = (0.0, 0.0)
            self.type_at_prompt('go\n')
            self.type_at_prompt('q\n')
            text = self.run_script()
        self.assertNotIn('PROBLEM', text)
        self.assertIn('DONE!', text)
        self.assertEqual([self.world.one.takeoffs, self.world.two.takeoffs], [0, 1])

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
                (Commander, ('send_zdistance_setpoint', 'send_stop_setpoint')),
                (PowerSwitch, ('stm_power_down', 'stm_power_up', 'close')),
                (fly_both.radiodriver, ('set_retries_before_disconnect',)),
                (Crazyflie, ('close_link',))):
            for name in names:
                self.assertTrue(callable(getattr(owner, name, None)), name)
        # send() looks at this queue. Making a RadioDriver doesn't open a radio.
        self.assertTrue(hasattr(fly_both.radiodriver.RadioDriver(), 'out_queue'))
        self.assertIn('link', vars(Crazyflie()))


if __name__ == '__main__':
    unittest.main()
