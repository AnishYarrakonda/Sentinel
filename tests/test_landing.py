"""Runs the drones' real landing code (landing.c) inside pretend drones. Simulation only."""

import ctypes
import math
import os
import random
import shutil
import subprocess
import tempfile
import unittest

from flight.pretend import PretendDrone, PretendTime
from flight.pretend_landing import PretendLanding
from sim.run_gust import sim_settings
from tests.test_flight import Air
from warning import packets
from warning.packets import HOLDING, LANDING, LOCKED, OFF, STOPPED, WATCHING

STUBS = {
    'app.h': '''#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
''',
    'app_channel.h': 'int appchannelSendDataPacket(void *data, size_t length);\n',
    'FreeRTOS.h': '#define T2M(x) (x)\n#define M2T(x) (x)\n',
    'task.h': 'uint32_t xTaskGetTickCount(void);\n',
    'crtp_supervisor.h': 'void crtpSupervisorSetEmergencyStop(void);\n',
    'supervisor.h': 'bool supervisorIsFlying(void);\n',
    'log.h': '''typedef int logVarId_t;
logVarId_t logGetVarId(const char *group, const char *name);
float logGetFloat(logVarId_t id);
#define LOG_GROUP_START(name)
#define LOG_ADD(type, name, address) const uint8_t *logged_##name = address;
#define LOG_GROUP_STOP(name)
''',
    'commander.h': '''#define COMMANDER_PRIORITY_CRTP 2
#define COMMANDER_PRIORITY_EXTRX 3
typedef enum { modeDisable = 0, modeAbs, modeVelocity } stab_mode_t;
typedef struct {
  struct { float x, y, z; } position;
  struct { float roll, pitch, yaw; } attitude;
  struct { stab_mode_t x, y, z, roll, pitch, yaw; } mode;
} setpoint_t;
void commanderSetSetpoint(setpoint_t *setpoint, int priority);
uint32_t commanderGetInactivityTime(void);
''',
    'glue.c': '''#include "app.h"
#include "app_channel.h"
#include "commander.h"
#include "crtp_supervisor.h"
#include "log.h"
#include "supervisor.h"
#include "task.h"
uint32_t (*now)(void); uint32_t (*idle)(void); int (*flying)(void); float (*state)(int);
void (*fly)(int, float, float, float, int); void (*lock)(void);
void (*answer)(const uint8_t *, int);
uint32_t xTaskGetTickCount(void) { return now(); }
uint32_t commanderGetInactivityTime(void) { return idle(); }
bool supervisorIsFlying(void) { return flying(); }
int logGetVarId(const char *group, const char *name) { (void)group; return name[1] ? 'w' : name[0]; }
float logGetFloat(int id) { return state(id); }
void crtpSupervisorSetEmergencyStop(void) { lock(); }
int appchannelSendDataPacket(void *data, size_t n) { answer(data, (int)n); return 1; }
void commanderSetSetpoint(setpoint_t *s, int priority) {
  int kind = s->mode.z == modeDisable ? 0 : s->mode.x == modeAbs ? 1 : 2;
  fly(kind, s->position.x, s->position.y, s->position.z, priority);
}
'''}
KINDS = ['off', 'position', 'level']


def build(folder):
    source = os.path.join(os.path.dirname(__file__), '..', 'warning', 'drone_app', 'src')
    for name, text in STUBS.items():
        with open(os.path.join(folder, name), 'w') as f:
            f.write(text)
    library = os.path.join(folder, 'landing.so')
    subprocess.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC',
                    '-I', folder, '-I', source, os.path.join(source, 'landing.c'),
                    os.path.join(folder, 'glue.c'), '-o', library], check=True)
    return library


class RealLanding:
    """landing.c with the same outside as PretendLanding."""

    count = 0

    def __init__(self, library, drone):
        RealLanding.count += 1
        copy = '%s.%d' % (library, RealLanding.count)      # each drone needs its own memory
        shutil.copy(library, copy)
        self.code = code = ctypes.CDLL(copy)
        number, small = ctypes.c_uint32, ctypes.c_float

        def state(name):
            where = dict(zip('xyz', drone.where()), w=drone.yaw)
            return where[chr(name)]

        def fly(kind, x, y, z, priority):
            aim = {0: None, 1: (x, y, z), 2: z}[kind]
            drone.fly(KINDS[kind], aim, priority)
        self.keep = {
            'now': ctypes.CFUNCTYPE(number)(drone.clock_ms),
            'idle': ctypes.CFUNCTYPE(number)(drone.idle_ms),
            'flying': ctypes.CFUNCTYPE(ctypes.c_int)(lambda: drone.is_flying()),
            'state': ctypes.CFUNCTYPE(small, ctypes.c_int)(state),
            'fly': ctypes.CFUNCTYPE(None, ctypes.c_int, small, small, small, ctypes.c_int)(fly),
            'lock': ctypes.CFUNCTYPE(None)(lambda: drone.lock()),
            'answer': ctypes.CFUNCTYPE(None, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int)(
                lambda data, n: drone.answer(bytes(data[:n])))}
        for name, function in self.keep.items():
            ctypes.c_void_p.in_dll(code, name).value = ctypes.cast(function,
                                                                  ctypes.c_void_p).value

    def hear(self, data):
        self.code.landingHear(data, ctypes.c_size_t(len(data)))

    def step(self):
        self.code.landingStep()

    @property
    def doing(self):
        return ctypes.POINTER(ctypes.c_uint8).in_dll(self.code, 'logged_doing')[0]


def command(wait_ms=1000, speed=300):
    return packets.STILL_HERE_LAYOUT.pack(packets.STILL_HERE, wait_ms, speed)


class One:
    """One pretend drone and a computer that sends to it, with a list of what the app did."""

    def __init__(self, make, seed=0):
        self.time = PretendTime()
        self.time.random = random.Random(seed)
        self.drone = PretendDrone(self.time, 'one', (0.0, 0.0, 0.0))
        self.drone.landing = self.app = make(self.drone)
        self.height, self.talks, self.steers, self.stops = 1.0, True, True, False
        self.did, self.told, self.states = [], [], [OFF]
        self.message = command()
        fly, lock = self.drone.fly, self.drone.lock
        self.drone.fly = lambda *a: (self.did.append((self.ms(), *a)), fly(*a))
        self.drone.lock = lambda: (self.did.append((self.ms(), 'lock')), lock())
        self.drone.answer = lambda data: self.told.append((self.ms(), data))
        self.turns = 0

    def ms(self):
        return self.time.now_us() // 1000

    def wait(self, seconds):
        for _ in range(round(seconds * 50)):
            if self.talks and self.turns % 10 == 0:
                self.drone.send_packet(self.message)
            if self.stops:
                self.drone.stop_motors()
            elif self.steers:
                self.drone.fly_to((0.0, 0.0, self.height))
            self.turns += 1
            self.time.sleep(0.02)
            if self.app.doing != self.states[-1]:
                self.states.append(self.app.doing)


@unittest.skipUnless(shutil.which('gcc'), 'needs a C compiler')
class LandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.library = build(folder.name)

    def real(self, drone):
        return RealLanding(self.library, drone)

    def both(self):
        return [One(make) for make in (self.real, PretendLanding)]

    def flying(self, one):
        one.wait(5)
        self.assertEqual((one.states, one.did), ([OFF, WATCHING], []))
        return one

    def landed(self, one, after=12):
        one.wait(after)
        self.assertIsNone(one.drone.dropped_from, 'it dropped')
        self.assertTrue(one.drone.landed_softly and one.drone.locked)
        self.assertEqual(one.states[-3:], [LANDING, STOPPED, LOCKED])

    def test_both_copies_do_the_same(self):
        """Hundreds of random mishaps, the same ones for the C code and the pretend copy."""
        seen, how = set(), set()
        for seed in range(150):
            runs = []
            for make in (self.real, PretendLanding):
                one, luck = One(make, seed), random.Random(seed)
                one.message = command(luck.choice([500, 1000, 1500]), luck.choice([100, 300, 500]))
                one.wait(4)
                for _ in range(12):
                    what = luck.randrange(7)
                    if what == 0:
                        one.talks = not one.talks
                    elif what == 1:
                        one.steers = not one.steers
                    elif what == 2:
                        one.drone.radio = not one.drone.radio
                    elif what == 3:
                        one.drone.broken = luck.choice([(), (), ('x_m',), ('z_m',)])
                    elif what == 4:
                        one.drone.push = [luck.choice([0.0, 0.0, 3.0]), 0.0, 0.0]
                    elif what == 5:
                        one.stops = luck.random() < 0.3
                    elif luck.random() < 0.1:
                        one.drone.flip()
                    one.wait(luck.choice([0.1, 0.5, 1.2, 3.0]))
                one.wait(5)
                runs.append(one)
            c, copy = runs
            self.assertEqual(c.states, copy.states, seed)
            for x, y in zip(self.changes(c), self.changes(copy), strict=True):
                # C uses smaller numbers, so it can be one 10 ms turn apart
                self.assertTrue(x[1] == y[1] and abs(x[0] - y[0]) <= 11, (seed, x, y))
            others = {step[0]: step for step in copy.did}
            for step in c.did:
                other = others.get(step[0])
                if other and other[1] == step[1]:
                    self.assertTrue(self.same(step, other), (seed, step, other))
            self.assertEqual([(ms, data[2:]) for ms, data in c.told],
                             [(ms, data[2:]) for ms, data in copy.told], seed)
            seen |= set(c.states)
            how |= {step[1] for step in c.did}
        self.assertEqual(seen, {OFF, WATCHING, HOLDING, LANDING, STOPPED, LOCKED})
        self.assertEqual(how, {'off', 'position', 'level', 'lock'})

    def changes(self, one):
        """When it began doing something else: (ms, what)."""
        return [(step[0], step[1]) for before, step in zip([(0, None)] + one.did, one.did)
                if before[1] != step[1]]

    def same(self, a, b):
        if isinstance(a, tuple):
            return len(a) == len(b) and all(map(self.same, a, b))
        if a is None or isinstance(a, str):
            return a == b
        return abs(a - b) < 0.001 or (a != a and b != b)

    def test_lost_radio_lands_softly_on_its_spot(self):
        for one in self.both():
            self.flying(one)
            one.drone.radio, began = False, one.ms()
            self.landed(one)
            times = {what[1]: what[0] - began for what in reversed(one.did)}
            self.assertTrue(200 <= times['position'] <= 500)       # first it holds its spot
            self.assertTrue(4000 <= times['off'] <= 6500, times)   # 1 m at 0.3 m/s, then off
            self.assertLess(math.hypot(*one.drone.position[:2]), 0.05)

    def test_only_the_still_here_stops(self):
        # Even if flying commands still come, no "still here" means land, and they're ignored.
        for one in self.both():
            self.flying(one)
            one.talks = False
            one.wait(1.3)
            one.height = 1.5
            self.landed(one)
            self.assertLess(one.drone.highest, 1.05)

    def test_coming_back(self):
        for one in self.both():
            self.flying(one)
            one.drone.radio = False
            one.wait(0.6)
            one.drone.radio = True         # soon enough: carry on
            one.wait(3)
            self.assertEqual(one.states, [OFF, WATCHING, HOLDING, WATCHING])
            one.drone.radio = False
            one.wait(2)
            one.drone.radio = True         # too late: it finishes landing
            self.landed(one)

    def test_emergency_stop_while_it_lands(self):
        for one in self.both():
            self.flying(one)
            one.talks = False
            one.wait(2)
            one.drone.cut()
            one.wait(0.1)
            self.assertTrue(one.drone.locked)
            self.assertIsNotNone(one.drone.dropped_from)

    def test_broken_sideways_position_comes_down_level(self):
        for one in self.both():
            self.flying(one)
            one.drone.radio, one.drone.broken = False, ('x_m',)
            self.landed(one)
            self.assertIn('level', one.drone.modes)

    def test_on_the_floor_nothing_moves(self):
        for one in self.both():
            one.steers = False
            one.wait(2)
            one.talks = False
            one.wait(5)
            self.assertEqual((one.did, one.drone.modes), ([], []))
            self.assertEqual(one.states, [OFF, WATCHING, OFF])

    def test_never_spins_up_just_after_a_landing(self):
        # The real "is it flying" stays true for 2 s after the motors stop.
        for one in self.both():
            self.flying(one)
            one.height = 0.0
            one.wait(4)
            one.stops = True
            one.wait(0.3)
            one.drone.is_flying = lambda: True
            one.drone.radio = False
            one.wait(5)
            self.assertEqual({what[1] for what in one.did}, {'off', 'lock'})

    def test_no_height(self):
        # Nothing can land it then. It only must not make things up.
        for one in self.both():
            self.flying(one)
            one.drone.radio, one.drone.broken = False, ('z_m',)
            one.wait(1.9)
            self.assertEqual(one.did, [])

    def test_bad_messages(self):
        for one in self.both():
            one.talks = one.steers = False
            for data in (command(499), command(1501), command(speed=49), command(speed=501),
                         b'L', command() + b'0'):
                one.drone.send_packet(data)
                one.wait(0.1)
            self.assertEqual(one.states, [OFF])
            self.assertEqual([packets.read_landing(data) for _, data in one.told],
                             [(OFF, 0, 0)] * 4)       # the last two get no answer at all
            one.drone.send_packet(command(1000, 300))
            one.wait(0.1)
            self.assertEqual(packets.read_landing(one.told[-1][1]), (WATCHING, 1000, 300))

    def test_whole_flights_with_the_real_code(self):
        def lose(air):
            air.set_at(8, air.follower, radio=False)

        def close(air):
            air.set_at(8, air.scout, link_open=False)

        def freeze(air):
            air.at(8, lambda: air.world.sleep(1.6))

        for mishap in (None, lose, close, freeze):
            with self.subTest(mishap):
                air = Air()
                for drone in air.drones.values():
                    drone.landing = self.real(drone)
                if mishap:
                    mishap(air)
                self.assertEqual(air.fly().stopped_early is None, mishap is None)
                for drone in air.drones.values():
                    self.assertIsNone(drone.dropped_from)
                    self.assertTrue(drone.landed_softly and drone.locked)

    def test_settings_the_app_would_refuse(self):
        for changes in ({'limits.land_if_radio_lost_s': 1.6}, {'flight.land_speed_m_s': 0.6}):
            with self.assertRaises(ValueError):
                packets.still_here(sim_settings(changes))


if __name__ == '__main__':
    unittest.main()
