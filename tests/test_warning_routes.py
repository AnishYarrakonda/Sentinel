"""Tests for warning/ and the drones' side of a gust test. Pretend drones only."""

import json
import math
import os
import shutil
import subprocess
import tempfile
import unittest

from flight.flight import Flight, run
from flight.gust_marks import broken_rules
from flight.gust_side import GustSide, check_gust_run
from flight.paths import make_plans
from flight.pretend import PretendDrone, PretendTime
from shared.gust_log import DISCARD_REASONS, RunLog, read
from shared.settings import SettingUnknown, SettingWrong
from shared.coordinates import follower_spot, scout_spot
from shared.warning import GustWarning, hold_before_sending_ms, pack, unpack
from sim.run_gust import sim_settings
from warning import packets, route_test
from warning.arrival import estimate
from warning.pretend_app import connect_apps
from warning.routes import Routes

ROUTES = ('computer', 'drone_to_drone')
DELAYS = (0, 100, 200, 300, 400, 500, 600)
APPROVED = {'flight.phase_0_page_approved': True}


def warning(number=1, hit_ms=1000.0, **changes):
    values = dict(gust_number=number, hit_time_ms=hit_ms, sent_time_ms=hit_ms, strength_m_s=1.5,
                  travel_speed_m_s=2.0, x_m=0.0, y_m=0.0, z_m=0.9)
    return GustWarning(**(values | changes))


class Gust:
    """Two pretend drones in the air, their warning apps, and the gust side."""

    def __init__(self, folder, route='computer', kind='scout', delay=0, changes=None):
        test = {'scout': 'T2', 'reference': 'T3', 'none': 'T1'}[kind]
        settings = sim_settings(APPROVED | {'run.warning_route': route, 'run.test': test,
                                            'run.added_delay_ms': delay} | (changes or {}))
        self.settings, self.world = settings, PretendTime()
        plans = make_plans(settings, {'scout': scout_spot(settings),
                                      'follower': follower_spot(settings)})
        apps = connect_apps(self.world)
        self.scout = PretendDrone(self.world, 'scout', plans['scout'].floor_spot, app=apps[0])
        self.follower = PretendDrone(self.world, 'follower', plans['follower'].floor_spot,
                                     clock_start_us=90_000_000, clock_rate=0.99998, app=apps[1])
        self.log = RunLog(folder, '2027-01-02_SIM-%s_run01' % test, settings)
        self.flight = Flight(settings, {'scout': self.scout, 'follower': self.follower}, plans,
                             self.world.now_us, lambda _: None, log=self.log)
        self.got = []           # what the follower's controller hears, and when
        self.side = GustSide(self.flight, lambda w, a: self.got.append((self.world.now_us(), w, a)))
        self.gust = {'gust_number': 1, 'test': test, 'warning': kind, 'added_delay_ms': delay}

    def wait(self, seconds):
        end = self.world.now_us() + seconds * 1e6
        run(self.flight, lambda: self.world.now_us() >= end, self.world.sleep)

    def take_off(self):
        self.wait(6)
        assert not self.flight.problems_before_takeoff(5_000_000)
        self.flight.take_off()
        for _ in range(100):
            if self.side.get_ready(self.gust):
                return
            self.wait(0.2)
        raise AssertionError('never ready')

    def warn(self, number=1):
        """The scout's own app, or the computer after the flap switch, sends a warning."""
        now = self.world.now_us() / 1000
        if self.gust['warning'] == 'reference':
            self.side.send_reference(pack(warning(number, now)))
        else:                       # the scout only knows its own clock and its own count
            self.scout.app.send_own(pack(warning(77, self.scout.clock_us() / 1000)))

    def whole_gust(self, warn=True, during=None):
        self.take_off()
        self.wait(1.5)
        switch = self.world.now_us()
        if warn:
            self.warn()
        if during:
            during()
        self.wait(4.2)
        self.side.gust_over(1, switch)
        return switch

    def finish(self):
        self.flight.finish()
        run(self.flight, sleep=self.world.sleep)
        self.flight.write()
        self.flight.write_clocks()
        self.log.close()


class RouteCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def gust(self, *args, **more):
        folder = tempfile.mkdtemp(dir=self.folder)
        gust = Gust(folder, *args, **more)
        self.addCleanup(gust.log.close)
        return gust


class BothRoutesTests(RouteCase):
    def test_every_route_kind_and_delay(self):
        for route in ROUTES:
            for kind in ('scout', 'reference'):
                for delay in DELAYS:
                    with self.subTest(route=route, kind=kind, delay=delay):
                        g = self.gust(route, kind, delay)
                        start = g.whole_gust()
                        self.assertEqual(len(g.got), 1)
                        when, heard, arrival = g.got[0]
                        trip = (when - start) / 1000
                        # One step of the flight program is 20 ms, and a trip is 2 hops.
                        self.assertGreaterEqual(trip, delay)
                        self.assertLess(trip, delay + 60)
                        self.assertEqual(heard.gust_number, 1)
                        self.assertAlmostEqual(heard.hit_time_ms, start / 1000, delta=5)
                        # Bracing is only allowed while the gust is still on its way.
                        self.assertEqual(arrival.brace, arrival.time_ms > when / 1000)
                        if delay < 500:
                            self.assertTrue(arrival.brace)
                        fields = g.side.log_fields()
                        self.assertIsNone(fields['discard_reason'])
                        waited = fields['warning_released_shared_us'] - fields[
                            'warning_arrived_shared_us']
                        self.assertGreaterEqual(waited, delay * 1000)
                        self.assertLess(waited, delay * 1000 + 45_000)

    def test_no_warning_test_tells_the_follower_nothing(self):
        for route in ROUTES:
            g = self.gust(route, 'none')
            g.whole_gust()          # even if the scout's app thinks it felt something
            self.assertEqual(g.got, [])
            self.assertEqual(g.follower.app.on_the_way, [])
            self.assertIsNone(g.side.log_fields()['warning_sent_shared_us'])
            with self.assertRaises(ValueError):
                g.side.send_reference(pack(warning()))

    def test_a_reference_test_ignores_the_scouts_own_warning(self):
        for route in ROUTES:
            g = self.gust(route, 'reference')
            g.take_off()
            g.scout.app.send_own(pack(warning()))
            g.wait(1)
            self.assertEqual(g.got, [])

    def test_the_computer_does_not_pass_on_a_warning_it_should_not_get(self):
        sent, heard = [], []
        routes = Routes('computer', {r: lambda data: sent.append(data) or True
                                     for r in ('scout', 'follower')}, lambda *e: heard.append(e))
        made = packets.from_drone(packets.MADE, 5, pack(warning()))
        for allowed in (False, True):
            routes.set_up(allowed, 0)
            sent.clear()
            routes.receive('scout', made)
            self.assertEqual((len(sent), len(heard)), (allowed, allowed))

    def test_the_computer_can_ask_the_scout_to_warn(self):
        for route in ROUTES:
            g = self.gust(route, 'scout')
            g.take_off()
            g.side.scout_warns(pack(warning(99, g.world.now_us() / 1000)))
            g.wait(1)
            (when, heard, _), = g.got
            self.assertEqual(heard.gust_number, 1)
            self.assertLess(abs(when / 1000 - heard.hit_time_ms), 60)

    def test_both_kinds_arrive_equally_fresh(self):
        """The scout's own warning is held back by one hop when it would have an advantage."""
        g = self.gust('computer', 'scout')
        g.take_off()
        self.assertEqual(g.scout.app.hold_ms, 0)
        g = self.gust('drone_to_drone', 'scout')
        g.take_off()
        self.assertEqual(g.scout.app.hold_ms, 9)
        self.assertEqual(g.follower.app.route, 0)

    def test_lost_warning_is_marked(self):
        for route in ROUTES:
            g = self.gust(route, 'scout')

            def lose():
                g.scout.app.lose_messages = True
                if route == 'computer':
                    g.follower.app = None
            g.take_off()
            lose()
            g.wait(1.5)
            switch = g.world.now_us()
            g.warn()
            g.wait(4.2)
            g.side.gust_over(1, switch)
            self.assertEqual(g.got, [])
            self.assertEqual(g.side.log_fields()['discard_reason'], 'radio_packet_lost')

    def test_a_scout_that_never_notices_is_still_a_valid_gust(self):
        g = self.gust('computer', 'scout')
        g.whole_gust(warn=False)
        self.assertIsNone(g.side.log_fields()['discard_reason'])

    def test_a_garbled_warning_is_ignored(self):
        g = self.gust('computer', 'scout')
        g.take_off()
        for data in (bytes(24), b'\xff' * 24, pack(warning(1, 5))):    # 5 ms: before the run
            g.scout.app.send_own(data)
            g.wait(0.3)
        self.assertEqual(g.got, [])
        self.assertTrue(g.side.still_ready())

    def test_a_warning_still_waiting_when_the_gust_ends_is_dropped(self):
        g = self.gust('computer', 'scout', 600)
        switch = g.whole_gust(warn=False)
        g.gust = g.gust | {'gust_number': 2}
        while not g.side.get_ready(g.gust):
            g.wait(0.1)
        g.warn()
        g.wait(0.2)                      # it arrived, but its added delay isn't over
        g.side.gust_over(2, switch)
        g.wait(1.5)
        self.assertEqual(g.got, [])

    def test_second_gust_starts_clean(self):
        g = self.gust('computer', 'scout', 200)
        g.whole_gust()
        g.gust = {'gust_number': 2, 'test': 'T1', 'warning': 'none', 'added_delay_ms': 0}
        for _ in range(50):
            if g.side.get_ready(g.gust):
                break
            g.wait(0.1)
        g.wait(1.5)
        g.scout.app.send_own(pack(warning(2)))
        g.wait(4.2)
        g.side.gust_over(2, g.world.now_us() - 4_200_000)
        self.assertEqual(len(g.got), 1)
        self.assertIsNone(g.side.log_fields()['warning_arrived_shared_us'])


class GustLogTests(RouteCase):
    def test_marks(self):
        def blind(g):
            g.follower.blind = True
            g.wait(0.15)
            g.follower.blind = False
        cases = [(blind, 'tracking_lost'),
                 (lambda g: g.flight.land('someone pressed ENTER'), 'stopped_early'),
                 (lambda g: (setattr(g.follower, 'silent', True), g.wait(0.1),
                             setattr(g.follower, 'silent', False)), 'radio_packet_lost'),
                 (lambda g: (setattr(g.follower, 'push', [0, 6.0, 0]), g.wait(0.2),
                             setattr(g.follower, 'push', [0, 0, 0])), 'tilt_limit')]
        for action, reason in cases:
            with self.subTest(reason):
                g = self.gust('computer', 'none')
                g.whole_gust(during=lambda: action(g))
                self.assertEqual(g.side.log_fields()['discard_reason'], reason)
                self.assertIn(reason, DISCARD_REASONS)

    def test_battery_marks(self):
        g = self.gust('computer', 'none', changes={'battery.min_usable_v': 4.14})
        g.whole_gust()
        self.assertEqual(g.side.log_fields()['discard_reason'], 'battery_out_of_range')

    def test_off_spot_before_the_gust(self):
        settings = sim_settings()

        def row(ms, off):
            return {'drone': 'follower', 'sender_time_shared_us': ms * 1000, 'x_m': off,
                    'y_m': 0.0, 'z_m': 1.0, 'command_x_m': 0.0, 'command_y_m': 0.0,
                    'command_z_m': 1.0, 'command_roll_deg': 0.0, 'command_pitch_deg': 0.0,
                    'battery_v': 4.0}
        for off, before, wanted in ((0.2, True, ['off_spot_before_gust']), (0.1, True, []),
                                    (math.nan, True, ['off_spot_before_gust']),
                                    (0.2, False, [])):         # after the gust hits it's a result
            rows = [row(ms, off if (ms < 1000) == before else 0.0) for ms in range(0, 5001, 10)]
            self.assertEqual(broken_rules(settings, rows, [], 1_000_000, False, False)[0], wanted)

    def test_log_files(self):
        g = self.gust('drone_to_drone', 'scout', 100)
        switch = g.whole_gust()
        g.finish()
        rows = [r for r in read(g.log.folder, 'samples') if r['gust_number'] == '1']
        times = [float(r['sender_time_shared_us']) - switch for r in rows]
        self.assertGreaterEqual(min(times), -1_000_000)
        self.assertLessEqual(max(times), 4_000_000)
        self.assertGreater(len(rows), 950)
        self.assertEqual({r['drone'] for r in rows}, {'scout', 'follower'})
        events = {r['event']: r for r in read(g.log.folder, 'events')}
        for name in ('warning_sent', 'warning_arrived', 'warning_released'):
            self.assertEqual(events[name]['gust_number'], '1')
            self.assertTrue(events[name]['arrival_time_shared_us'])
        self.assertEqual(json.loads(events['gust_mark']['detail']), [])
        self.assertIsNone(g.flight.stopped_early)

    def test_not_ready_when_off_its_spot_or_landing(self):
        g = self.gust('computer', 'none')
        g.take_off()
        g.follower.push = [0.0, 4.0, 0.0]
        g.wait(0.45)
        self.assertFalse(g.side.get_ready(g.gust))
        g = self.gust('computer', 'none')
        g.take_off()
        self.assertTrue(g.side.still_ready())
        g.flight.land('test')
        self.assertFalse(g.side.still_ready())

    def test_gate(self):
        with self.assertRaises(SettingWrong):
            check_gust_run(sim_settings())
        with self.assertRaises(SettingUnknown):
            check_gust_run(sim_settings(APPROVED | {'battery.min_usable_v': 'unknown: x'}))
        with self.assertRaises(SettingUnknown):
            check_gust_run(sim_settings(APPROVED | {'warning.radio_hop_ms': 'unknown: x',
                                                    'run.warning_route': 'drone_to_drone'}))
        check_gust_run(sim_settings(APPROVED | {'battery.min_usable_v': 'unknown: x'}), True)


class ArrivalTests(unittest.TestCase):
    def test_distance_over_speed(self):
        a = estimate(sim_settings(), warning(hit_ms=1000), 1.5, 1100)
        self.assertEqual((a.time_ms, a.left_ms, a.brace), (1750, 650, True))

    def test_follows_the_moving_follower(self):
        near = estimate(sim_settings(), warning(), 1.2, 1100)
        far = estimate(sim_settings(), warning(), 1.8, 1100)
        self.assertAlmostEqual(far.time_ms - near.time_ms, 300, places=3)

    def test_when_it_can_not_be_trusted(self):
        for speed in (0.0, 0.29, -1.0, math.nan, None):
            a = estimate(sim_settings(), warning(travel_speed_m_s=speed), 1.5, 1100)
            self.assertEqual((a.time_ms, a.brace), (None, False), speed)
        self.assertFalse(estimate(sim_settings(), warning(), math.nan, 1100).brace)
        self.assertFalse(estimate(sim_settings(), warning(), -0.5, 1100).brace)
        late = estimate(sim_settings(), warning(), 1.5, 2000)
        self.assertEqual((late.left_ms, late.brace), (-250, False))


class RouteTestTests(unittest.TestCase):
    def test_pretend_run(self):
        settings = sim_settings({'route_test.messages': 40})
        links, now_us, sleep = route_test.pretend_links(settings)
        results = route_test.RouteTest(settings, links, now_us, sleep).run()
        for route, r in results.items():
            self.assertEqual((r['sent'], r['lost_share'], r['passes']), (40, 0, True), route)
        # Known from the pretend delays: 2 hops of 2-5 ms, against 1 hop of 1-3 ms
        self.assertTrue(4 <= results['computer']['median_ms'] <= 13)
        self.assertTrue(0 <= results['drone_to_drone']['median_ms'] <= 5)
        for link in links.values():        # the motors never got a single command
            self.assertEqual((link.modes, link.heard_us), ([], None))

    def test_all_drone_to_drone_messages_lost(self):
        settings = sim_settings({'route_test.messages': 20})
        links, now_us, sleep = route_test.pretend_links(settings)
        links['scout'].app.lose_messages = True
        results = route_test.RouteTest(settings, links, now_us, sleep).run()
        self.assertFalse(results['drone_to_drone']['passes'])
        self.assertEqual(route_test.advice(results)[0], 'computer')

    def test_no_app_on_the_drones(self):
        settings = sim_settings()
        links, now_us, sleep = route_test.pretend_links(settings)
        links['follower'].app = None
        with self.assertRaisesRegex(RuntimeError, 'warning app'):
            route_test.RouteTest(settings, links, now_us, sleep).run()

    def test_advice(self):
        settings = sim_settings()

        def result(ways, sent=100):
            return route_test.summary(settings, sent, ways, ways)
        good, slow, shaky = [10.0] * 100, [30.0] * 100, [10.0] * 90 + [40.0] * 10
        for a, b, wanted in ((good, good, 'computer'), (slow, good, 'drone_to_drone'),
                             ([20.0] * 100, good, 'drone_to_drone'), (good, shaky, 'computer'),
                             (slow, shaky, None), (good[:90], good, 'drone_to_drone'),
                             ([], [], None)):
            self.assertEqual(route_test.advice({'computer': result(a),
                                                'drone_to_drone': result(b)})[0], wanted)


STUBS = {
    'app.h': '#pragma once\n#include <stdbool.h>\n#include <stddef.h>\n#include <stdint.h>\n',
    'app_channel.h': '''#pragma once
#include <stddef.h>
#include <stdint.h>
#define APPCHANNEL_MTU 30
int appchannelSendDataPacket(void *data, size_t length);
size_t appchannelReceiveDataPacket(void *data, size_t max, int wait);
''',
    'FreeRTOS.h': '''#pragma once
#include <stdint.h>
#define pdTRUE 1
#define T2M(x) (x)
#define M2T(x) (x)
''',
    'queue.h': '''#pragma once
typedef void *QueueHandle_t;
QueueHandle_t xQueueCreate(int count, int size);
int xQueueSend(QueueHandle_t q, const void *item, int wait);
int xQueueReceive(QueueHandle_t q, void *item, int wait);
''',
    'task.h': '#pragma once\nuint32_t xTaskGetTickCount(void);\nvoid vTaskDelay(int);\n',
    'radiolink.h': '''#pragma once
#include <stdbool.h>
#include <stdint.h>
#define P2P_MAX_DATA_SIZE 60
typedef struct { uint8_t size; uint8_t rssi; uint8_t port; uint8_t data[60]; } P2PPacket;
typedef void (*P2PCallback)(P2PPacket *);
void p2pRegisterCB(P2PCallback cb);
bool radiolinkSendP2PPacketBroadcast(P2PPacket *p2pp);
''',
    # Reads lines such as "C 12 <hex>" (from the computer at 12 ms), "D" (from the other
    # drone) and "T 20" (nothing, just time), and prints what the app sends.
    'main.c': r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "app.h"
#include "app_channel.h"
#include "queue.h"
#include "radiolink.h"
void warningStart(void); void warningStep(void);
static uint32_t now; static P2PCallback callback;
static uint8_t in[64]; static size_t inSize;
static uint8_t items[8][64]; static int count, itemSize;
uint32_t xTaskGetTickCount(void) { return now; }
void vTaskDelay(int t) { (void)t; }
QueueHandle_t xQueueCreate(int n, int size) { (void)n; itemSize = size; return items; }
int xQueueSend(QueueHandle_t q, const void *item, int w) {
  (void)q; (void)w; if (count == 8) return 0; memcpy(items[count++], item, itemSize); return 1; }
int xQueueReceive(QueueHandle_t q, void *item, int w) {
  (void)q; (void)w; if (!count) return 0; memcpy(item, items[0], itemSize);
  memmove(items[0], items[1], 7 * 64); count--; return 1; }
static void show(char who, const uint8_t *d, size_t n) {
  printf("%c %u ", who, (unsigned)now); for (size_t i = 0; i < n; i++) printf("%02x", d[i]);
  printf("\n"); }
void landingHear(const uint8_t *d, size_t n) { show('L', d, n); }   // see test_landing.py
void landingStep(void) {}
int appchannelSendDataPacket(void *d, size_t n) { show('U', d, n); return 1; }
size_t appchannelReceiveDataPacket(void *d, size_t max, int w) {
  (void)w; size_t n = inSize < max ? inSize : max; memcpy(d, in, n); inSize = 0; return n; }
void p2pRegisterCB(P2PCallback cb) { callback = cb; }
bool radiolinkSendP2PPacketBroadcast(P2PPacket *p) { show('B', p->data, p->size); return true; }
int main(void) {
  char kind, hex[200]; unsigned at; warningStart();
  while (scanf(" %c %u %199s", &kind, &at, hex) == 3) {
    while (now < at) { now++; warningStep(); }
    size_t n = strlen(hex) / 2; uint8_t data[64];
    for (size_t i = 0; i < n; i++) { unsigned v; sscanf(hex + 2 * i, "%2x", &v); data[i] = v; }
    if (kind == 'C') { memcpy(in, data, n); inSize = n; }
    if (kind == 'D') { P2PPacket p = {.size = n, .port = 7}; memcpy(p.data, data, n); callback(&p); }
    if (kind == 'X') { P2PPacket p = {.size = n, .port = 3}; memcpy(p.data, data, n); callback(&p); }
    warningStep();
  }
  return 0;
}
'''}


class DroneAppTests(unittest.TestCase):
    """Runs the drones' real C code on this computer, next to the pretend copy."""

    @unittest.skipUnless(shutil.which('gcc'), 'needs a C compiler')
    def test_c_code_answers_like_the_pretend_app(self):
        one, two = pack(warning(1)), pack(warning(2))
        script = [('C', 5, packets.OWN + one)]                    # not set up yet: silent
        for route in ('off', 'computer', 'drone_to_drone'):
            for hold in (0, 9):
                start = script[-1][1] + 50
                script += [('C', start, packets.set_up(route, hold)),
                           ('C', start + 5, packets.OWN + one),
                           ('C', start + 9, packets.OWN + two),    # while one is still held
                           ('C', start + 30, packets.PASS_ON + one),
                           ('C', start + 35, packets.DELIVER + two),
                           ('D', start + 40, one),
                           ('X', start + 42, one),                 # someone else's port
                           ('C', start + 44, b'W' + one[:10])]     # cut short
        script.append(('C', script[-1][1] + 5, packets.still_here(sim_settings())))
        script.append(('T', script[-1][1] + 50, b'\0'))
        c, pretend = self.run_c(script), self.run_pretend(script)
        self.assertEqual(c, pretend)
        self.assertGreater(len(c), 30)

    def run_c(self, script):
        source = os.path.join(os.path.dirname(__file__), '..', 'warning', 'drone_app', 'src')
        with tempfile.TemporaryDirectory() as folder:
            for name, text in STUBS.items():
                with open(os.path.join(folder, name), 'w') as f:
                    f.write(text)
            program = os.path.join(folder, 'app')
            subprocess.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-I', folder,
                            '-I', source, os.path.join(source, 'warning_app.c'),
                            os.path.join(folder, 'main.c'), '-o', program], check=True)
            out = subprocess.run([program], input='\n'.join(
                '%s %d %s' % (kind, at, data.hex()) for kind, at, data in script),
                capture_output=True, text=True, check=True).stdout
        return [(who, int(at), bytes.fromhex(data))
                for who, at, data in map(str.split, out.splitlines())]

    def run_pretend(self, script):
        from warning.pretend_app import PretendApp
        sent, clock = [], [0]

        class Drone:
            def clock_us(self):
                return clock[0] * 1000

            def send_up_to_computer(self, data):
                sent.append(('U', clock[0], data))
        app = PretendApp(PretendTime())
        app.drone = Drone()
        app._broadcast = lambda data: sent.append(('B', clock[0], data))
        for kind, at, data in script:
            while clock[0] < at:
                clock[0] += 1
                app.tick()
            if kind == 'C' and data[:1] == packets.STILL_HERE:
                sent.append(('L', clock[0], data))     # it only goes to landing.c
            elif kind == 'C':
                app.hear_computer(data)
            elif kind == 'D':
                app.hear_drone(data)
            app.tick()
        return sent

    def test_messages_fit(self):
        data = pack(warning())
        self.assertEqual(len(data), 24)
        self.assertLessEqual(len(packets.from_drone(packets.ARRIVED, 2 ** 32 - 1, data)),
                             packets.MOST_BYTES)
        self.assertEqual(unpack(packets.read_from_drone(
            packets.from_drone(packets.MADE, 7, data))[2]).gust_number, 1)
        for junk in (b'', b'A', b'Z' * 29, b'C', b'S' + b'0' * 40):
            self.assertIsNone(packets.read_from_drone(junk))


if __name__ == '__main__':
    unittest.main()
