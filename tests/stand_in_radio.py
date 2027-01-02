"""A stand-in for the Crazyradio, so the real-drone part of the app can be tested. No radio.

    python -m tests.stand_in_radio --no-browser

starts the app as if with --real, but the "real" drone is a pretend one. drone_app/browser_check.js
uses it. SWITCH=on in the environment makes the real flights look switched on, only in here.
"""

import os
import sys
import unittest.mock

from drone_app import real
from drone_app.pretend import RealSpeed
from flight import two_marks
from flight.pretend import PretendDrone, PretendTime


class StandInDrone(PretendDrone):
    closed_at = None
    station_2_heard = 1.0          # the share of the time

    def connect(self, rate_hz, tries=3):
        return True

    def close(self):
        self.closed_at = self.position[2], self.mode
        self.link_open = False

    def _reading(self):
        if (self.time.now_us() // 100_000) % 10 < 10 * self.station_2_heard:
            self.station_2 = self.angle + 1
        return super()._reading() | {'angles': (self.angle, getattr(self, 'station_2', 0.5))}


class StandInRadio:
    """The same three functions as real.Radio."""

    def __init__(self, world=None):
        self.world = world or PretendTime()
        self.now_us, self.sleep = self.world.now_us, self.world.sleep
        self.drones, self.answers, self.changes = [], True, {}

    def connect(self, name, settings):
        if not self.answers:
            raise real.NoDrone('%s is not answering. %s.' % (name, real.HELP))
        drone = StandInDrone(self.world, name, (*two_marks.MARKS[name][0], 0.0), motion=settings)
        for what, value in self.changes.items():
            setattr(drone, what, value)
        self.drones.append(drone)
        return drone


def switched_on(on=True):
    """Real flights switched on, for as long as a test runs. The settings file stays as it is."""
    before = two_marks.load
    return unittest.mock.patch.object(two_marks, 'load', lambda: before().changed(
        {'drone_app.real_flights_allowed': on}))


if __name__ == '__main__':
    from drone_app.__main__ import main

    class InRealTime(StandInRadio):
        def __init__(self):
            super().__init__(RealSpeed())
            self.changes = {'station_2_heard': float(os.environ.get('STATION_2', 1))}
            self.now_us = self.catch_up

        def catch_up(self):        # the drone lives on between flights too
            self.world.sleep(0)
            return self.world.now_us()
    real.Radio = InRealTime
    with switched_on(os.environ.get('SWITCH') == 'on'):
        raise SystemExit(main(['--real', *sys.argv[1:]]))
