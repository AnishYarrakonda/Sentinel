"""Compares the two warning routes, so a person can choose one.

The motors never start: this program has no command that flies. Both drones sit on
the floor, turned on, with the warning app on them (see drone_app/README.md).

    python -m warning.route_test --pretend     try it with no hardware
    python -m warning.route_test               with both drones on

It sends fake warnings in turns by each route and measures how long each one takes
from the scout to the follower. The plan's limits: middle time under 25 ms and
jitter under 10 ms.
"""

import argparse
import statistics
import struct
import time

from flight.drone_clock import DroneClock
from shared.settings import load
from shared.warning import GustWarning, pack, unpack
from warning.routes import Routes

IN_A_ROW = 20          # messages by one route before switching to the other
ROUTES = ('computer', 'drone_to_drone')
CLOCK_START_S = 5      # listen this long first, to line up the clocks


class RouteTest:
    def __init__(self, settings, links, now_us, sleep):
        """links: {'scout': RadioDrone, 'follower': RadioDrone}, already connected."""
        self.settings, self.links, self.now_us, self.sleep = settings, links, now_us, sleep
        self.clocks = {role: DroneClock(settings) for role in links}
        self.trips = {route: {} for route in ROUTES}    # number -> {step: time in us}
        self.routes = None
        self.pinged_us = self.arrived_us = None

    def step(self):
        """Listen to both drones and keep their clocks lined up."""
        now = self.now_us()
        if self.pinged_us is None or now - self.pinged_us > 200_000:
            self.pinged_us = now
            for link in self.links.values():
                link.ping()
        for role, link in self.links.items():
            clock = self.clocks[role]
            while link.echoes:
                clock.saw_ping(link.echoes.popleft())
            while link.readings:
                arrived, reading = link.readings.popleft()
                clock.saw_reading(reading['sender_time_us'], arrived)
            while link.packets:
                arrived, data = link.packets.popleft()
                self.arrived_us = arrived
                if self.routes:
                    self.routes.receive(role, data)
        if any(clock.problem for clock in self.clocks.values()):
            raise RuntimeError('a drone restarted during the test. Start again')

    def step_for(self, seconds):
        end = self.now_us() + seconds * 1e6
        while self.now_us() < end:
            self.step()
            self.sleep(0.002)

    def _note(self, name, role, clock_ms, data):
        trip = self.trips[self.routes.route].setdefault(unpack(data).gust_number, {})
        trip.setdefault(name, self.clocks[role].live_us(clock_ms * 1000))
        trip.setdefault(name + '_at_computer', self.arrived_us)

    def run(self):
        get = self.settings.get
        self.step_for(CLOCK_START_S)
        if not all(clock.ready for clock in self.clocks.values()):
            raise RuntimeError('a drone is not sending readings, so its clock is unknown')
        wanted, number = get('route_test.messages'), 0
        while number < 2 * wanted:
            route = ROUTES[(number // IN_A_ROW) % 2]
            self.routes = Routes(route, {r: link.send_packet for r, link in self.links.items()},
                                 self._note)
            for _ in range(5):
                self.routes.set_up(True, 0)
                self.step_for(0.2)
                if self.routes.is_ready():
                    break
            else:
                raise RuntimeError('no answer from the warning app. Is it on both drones?')
            for _ in range(IN_A_ROW):
                number += 1
                self.send_one(route, number)
                self.step_for(get('route_test.every_ms') / 1000)
            self.step_for(get('route_test.lost_after_ms') / 1000)   # let late ones arrive
        return {route: self.result(route) for route in ROUTES}

    def send_one(self, route, number):
        now = self.now_us() / 1000
        data = pack(GustWarning(number, now, now, 1.0, 1.0, 0.0, 0.0, 0.0))
        self.trips[route][number] = {'asked': self.now_us()}
        self.routes.scout_warns(data)

    def result(self, route):
        trips = self.trips[route].values()
        ways = [(t['arrived'] - t['made']) / 1000 for t in trips if 'made' in t and 'arrived' in t]
        # One hop between a drone and the computer. The computer's route needs only this one.
        hops = [(t['made_at_computer'] - t['made']) / 1000 for t in trips if 'made' in t]
        if route == 'drone_to_drone':
            hops = [(t['made'] - t['asked']) / 1000 for t in trips if 'made' in t]
        return summary(self.settings, len(trips), ways, hops)


def summary(settings, sent, ways, hops):
    """Middle time, jitter and share lost, and whether they meet the plan's limits.

    The plan doesn't say how to work out jitter. Here it is how much longer than the
    middle time the slowest 5 percent take (proposed).
    """
    get = settings.get
    lost = 1 - len(ways) / sent if sent else 1.0
    if len(ways) < 20:
        return {'sent': sent, 'lost_share': lost, 'median_ms': None, 'jitter_ms': None,
                'worst_ms': None, 'hop_ms': None, 'passes': False}
    middle = statistics.median(ways)
    slow = statistics.quantiles(ways, n=20)[-1]
    return {'sent': sent, 'lost_share': lost, 'median_ms': middle, 'jitter_ms': slow - middle,
            'worst_ms': max(ways), 'hop_ms': statistics.median(hops),
            'passes': (middle < get('limits.max_radio_median_ms')
                       and slow - middle < get('limits.max_radio_jitter_ms')
                       and lost <= get('route_test.max_lost_share'))}


def advice(results):
    """Which route to use, in one sentence, with the reason."""
    passed = [route for route in ROUTES if results[route]['passes']]
    if not passed:
        return None, 'Neither route meets the limits. Fix that before any warning test.'
    if len(passed) == 1:
        return passed[0], 'Use %s. It is the only one that meets the limits.' % passed[0]
    computer, direct = (results[route]['median_ms'] for route in ROUTES)
    if computer - direct > 5:
        return 'drone_to_drone', ('Both meet the limits. drone_to_drone is %.0f ms faster.'
                                  % (computer - direct))
    return 'computer', ('Both meet the limits and are about as fast. Use computer, because '
                        'every message is confirmed and logged.')


def show(results):
    for route, r in results.items():
        if r['median_ms'] is None:
            print('%-15s only %.0f%% of %d arrived. FAILS' % (
                route, 100 * (1 - r['lost_share']), r['sent']))
        else:
            print('%-15s middle %.1f ms, jitter %.1f ms, worst %.1f ms, lost %.1f%%. %s' % (
                route, r['median_ms'], r['jitter_ms'], r['worst_ms'], 100 * r['lost_share'],
                'PASSES' if r['passes'] else 'FAILS'))
    route, why = advice(results)
    print(why)
    if route:
        print('If you agree, put these in shared/settings.toml:')
        print('  warning_route = "%s"' % route)
        print('  radio_hop_ms = %.1f' % results[route]['hop_ms'])
    print('Times can be a few ms off, because each drone counts in whole milliseconds.')


def pretend_links(settings):
    from flight.pretend import PretendDrone, PretendTime
    from warning.pretend_app import connect_apps
    world = PretendTime()
    scout, follower = connect_apps(world)
    links = {'scout': PretendDrone(world, 'pretend scout', (0, 0, 0), app=scout),
             'follower': PretendDrone(world, 'pretend follower', (1.5, 0, 0),
                                      clock_start_us=90_000_000, clock_rate=0.99998,
                                      app=follower)}
    return links, world.now_us, world.sleep


def main(words=None):
    parser = argparse.ArgumentParser(description='Compare the two warning routes. Never flies.')
    parser.add_argument('--pretend', action='store_true', help='use pretend drones')
    args = parser.parse_args(words)
    settings = load().changed({'run.warning_route': 'drone_to_drone'})   # its slower radio too
    if args.pretend:
        links, now_us, sleep = pretend_links(settings)
        print('PRETEND DRONES. Made-up numbers for testing code, not a result.')
    else:
        from flight.radio_drone import RadioDrone, address_for, start_radio
        began = time.monotonic_ns()

        def now_us():
            return (time.monotonic_ns() - began) // 1000
        sleep = time.sleep
        start_radio()
        links = {}
        for role in ('scout', 'follower'):
            name = settings.get('run.%s_drone' % role)
            links[role] = RadioDrone(name, address_for(settings, name), now_us)
    try:
        if not args.pretend:
            for link in links.values():
                print('Connecting to %s...' % link.name)
                if not link.connect(settings.get('logging.drone_rate_hz')):
                    raise RuntimeError('%s is not answering. Is it on?' % link.name)
        print('Testing for about %d seconds. The motors stay off.' % (
            2 * settings.get('route_test.messages') * settings.get('route_test.every_ms') / 1000
            + 30))
        show(RouteTest(settings, links, now_us, sleep).run())
    except (RuntimeError, struct.error) as why:
        print('STOPPED: %s' % why)
        return 1
    finally:
        if not args.pretend:
            for link in links.values():
                link.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
