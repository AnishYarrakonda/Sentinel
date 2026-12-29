"""Pretend copy of warning/drone_app/src/landing.c, for the pretend drones.

tests/test_landing.py runs the real C code next to this and checks that both do the same.
"""

import math

from warning import packets
from warning.packets import HOLDING, LANDING, LOCKED, OFF, STOPPED, WATCHING

EVERY_MS, HOLD_AFTER_MS = 10, 400
TRAILS_MS, SLOW_LANDING_MS, STOPPED_MS = 500, 3000, 3000
ON_THE_FLOOR_M, LOST_SPOT_M = 0.10, 0.5
COMPUTER, ABOVE_COMPUTER = 2, 3      # the firmware's priorities


class PretendLanding:
    def __init__(self, drone):
        """drone needs: clock_ms(), where() -> (x, y, z), is_flying(), idle_ms(),
        fly(mode, aim, priority), lock() and answer(data)."""
        self.drone, self.doing = drone, OFF
        self.wait_ms = self.speed_mm_s = 0
        self.heard = self.started = self.stepped = 0
        self.spot, self.height, self.only_level = (0.0, 0.0), 0.0, False

    def hear(self, data):
        if len(data) != packets.STILL_HERE_LAYOUT.size:
            return
        _, wait_ms, speed = packets.STILL_HERE_LAYOUT.unpack(data)
        if packets.landing_settings_ok(wait_ms, speed):
            self.wait_ms, self.speed_mm_s = wait_ms, speed
            self.heard = self.drone.clock_ms()
            if self.doing in (OFF, HOLDING):
                self.doing = WATCHING
        self.drone.answer(packets.LANDING_LAYOUT.pack(
            packets.STILL_HERE, self.doing, self.wait_ms, self.speed_mm_s))

    def _start(self, doing):
        self.doing, self.started = doing, self.drone.clock_ms()

    def _remember_spot(self):
        *self.spot, self.height = self.drone.where()
        self.only_level = False

    def _go_to(self, height, priority):
        x, y, _ = self.drone.where()
        if not math.hypot(x - self.spot[0], y - self.spot[1]) < LOST_SPOT_M:
            self.only_level = True
        if self.only_level:
            self.drone.fly('level', height, priority)
        else:
            self.drone.fly('position', (*self.spot, height), priority)

    def _stop(self):
        self.drone.fly('off', None, ABOVE_COMPUTER)

    def _land(self):
        seconds = (self.drone.clock_ms() - self.started) / 1000
        speed, trails = self.speed_mm_s / 1000, TRAILS_MS / 1000
        needed = self.height / speed + trails
        is_down = seconds > needed and self.drone.where()[2] < ON_THE_FLOOR_M
        if is_down or seconds > needed + SLOW_LANDING_MS / 1000:
            self._start(STOPPED)
            self._stop()
        else:
            self._go_to(max(self.height - speed * (seconds + trails), 0.0), ABOVE_COMPUTER)

    def step(self):
        drone, now = self.drone, self.drone.clock_ms()
        if self.doing in (OFF, LOCKED) or now - self.stepped < EVERY_MS:
            return
        self.stepped = now
        lost = now - self.heard >= self.wait_ms
        if self.doing in (WATCHING, HOLDING):
            height = drone.where()[2]
            if not drone.is_flying():
                self.doing = OFF if lost else WATCHING
            elif not math.isfinite(height):
                return
            elif lost and height < ON_THE_FLOOR_M:
                self._start(STOPPED)
                self._stop()
            elif lost:
                if self.doing == WATCHING:
                    self._remember_spot()
                self.height = height
                self._start(LANDING)
                self._land()
            elif self.doing == HOLDING:
                self._go_to(self.height, COMPUTER)
            elif drone.idle_ms() > HOLD_AFTER_MS and height >= ON_THE_FLOOR_M:
                self._remember_spot()
                self._start(HOLDING)
                self._go_to(self.height, COMPUTER)
        elif self.doing == LANDING:
            if drone.is_flying():
                self._land()
            else:
                self._start(STOPPED)
                self._stop()
        elif now - self.started < STOPPED_MS:
            self._stop()
        else:
            drone.lock()
            self.doing = LOCKED
