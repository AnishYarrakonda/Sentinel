"""Pretend Arduino and pretend Picos. No USB port is opened.

Both copy the replies of the real programs in firmware/ (rig_controller 1.3 and
fan_pico 1), so code that talks to one can talk to the other. A Pico understands:

    f R1C1 40    set one fan to 40 percent     ->  OK,FAN,R1C1,40
    s            status                        ->  STATUS,<board number>,<fans on>
    k            keep going, I'm still here    ->  (no reply)
    x            stop: all its fans to 0       ->  OK,STOP
    (nothing heard for 1 second)               ->  fans to 0, FAULT,QUIET
"""

from sim.world import DeviceClock, Link


class PretendArduino:
    """The rig program, version 1.3: flaps, flap switch, hub speeds and wind sensor."""

    def __init__(self, world, wall, reply_to):
        get = world.settings.get
        self.world, self.wall = world, wall
        self.clock = DeviceClock(world, get('sim.arduino_clock_start_us'),
                                 get('sim.arduino_clock_rate'), get('arduino.clock_wraps_at_us'))
        self.reply = Link(world, 'usb', reply_to).send
        self.mode = 'closed'        # closed, held or gust
        self.fan_percent = 0
        self.gust_id = self.gust_ms = 0
        self.open_us = self.switch_us = None
        self.opened_at = 0
        self.waiting_for_switch = False
        self.heard_us = world.now_us
        self.wind_on, self.wind_readings = False, []
        world.every(1000, self._check)
        world.every(1_000_000 // get('wind_sensor.readings_per_s'), self._read_wind)
        self.reply('INFO,SENTINEL rig_controller v1.3 ready')

    def _switch_pressed(self):
        return self.wall.flaps_open(self.world.now_us) >= 1.0

    def _open(self):
        self.wall.move_flaps(1.0)
        self.open_us, self.opened_at = self.clock.now_us(), self.world.now_us
        self.switch_us, self.waiting_for_switch = None, True

    def _close(self):
        was_gust = self.mode == 'gust'
        self.wall.move_flaps(0.0)
        self.mode, self.waiting_for_switch = 'closed', False
        return self.clock.now_us(), was_gust

    def _gust_line(self, close_us):
        switch = -1 if self.switch_us is None else self.switch_us
        self.reply('GUST,%d,%d,%d,%d,%d'
                   % (self.gust_id, self.gust_ms, self.open_us, switch, close_us))

    def _check(self):
        """What the real program does over and over in loop()."""
        open_for_ms = (self.world.now_us - self.opened_at) / 1000
        if self.waiting_for_switch and self._switch_pressed():
            self.waiting_for_switch = False
            self.switch_us = self.clock.now_us()
            # The old version 1.1 stayed silent during a gust. See the sim README.
            if self.mode == 'held' or self.world.settings.get('sim.switch_sent_during_gust'):
                self.reply('EVT,SWITCH,%d' % self.switch_us)
        elif (self.waiting_for_switch
              and open_for_ms >= self.world.settings.get('arduino.switch_timeout_ms')):
            self.fan_percent = 0
            close_us, was_gust = self._close()
            self.reply('FAULT,SWITCH_TIMEOUT')
            if was_gust:
                self._gust_line(close_us)
        if self.mode == 'gust' and open_for_ms >= self.gust_ms:
            self._gust_line(self._close()[0])
        quiet_ms = (self.world.now_us - self.heard_us) / 1000
        if ((self.fan_percent > 0 or self.mode != 'closed')
                and quiet_ms > self.world.settings.get('arduino.stop_if_quiet_ms')):
            self.fan_percent = 0
            close_us, was_gust = self._close()
            self.reply('FAULT,QUIET')
            if was_gust:
                self._gust_line(close_us)

    def _wind_counts(self):
        return -1, -1                     # no wind sensor is connected

    def _read_wind(self):
        if not self.wind_on:
            return
        self.wind_readings.append((self.clock.now_us(), *self._wind_counts()))
        del self.wind_readings[:-64]
        if not self.waiting_for_switch:   # nothing may stand in front of the switch message
            for reading in self.wind_readings:
                self.reply('WIND,%d,%d,%d' % reading)
            self.wind_readings = []

    def _wind(self, on):
        if on not in (0, 1):
            self.reply('ERR,RANGE')
            return
        self.wind_on, self.wind_readings = on == 1, []
        self.reply('OK,WIND,%d' % on)

    def _hub_rpms(self):
        return [self.wall.rpm()] * 3      # every hub shows the average of the whole wall

    def receive(self, line):
        """One command, the same letters as the real program."""
        self.heard_us = self.world.now_us
        command, _, value = line.strip().lower().partition(' ')
        if command == 'x':
            self.fan_percent = 0
            close_us, was_gust = self._close()
            self.reply('OK,STOP')
            if was_gust:
                self._gust_line(close_us)
        elif command in ('f', 'g', 'w'):
            if not value:
                self.reply('ERR,MISSING_VALUE')
            elif not value.strip().lstrip('+-').isdigit():
                self.reply('ERR,BAD_NUMBER')
            elif command == 'f':
                self._set_fans(int(value))
            elif command == 'w':
                self._wind(int(value))
            else:
                self._gust(int(value))
        elif command not in ('o', 'c', 's', 't', 'k'):
            self.reply('ERR,UNKNOWN_COMMAND')
        elif value:
            self.reply('ERR,UNEXPECTED_VALUE')
        elif command == 'o':
            if self.mode == 'gust':
                self.reply('ERR,BUSY')
            else:
                self._open()
                self.mode = 'held'
                self.reply('OK,OPEN,%d' % self.open_us)
        elif command == 'c':
            close_us, was_gust = self._close()
            self.reply('OK,CLOSE,%d' % close_us)
            if was_gust:
                self._gust_line(close_us)
        elif command == 't':
            self.reply('OK,TIME,%d' % self.clock.now_us())
        elif command == 's':
            self.reply('STATUS,%d,%d,%d,%d,%d,%s,%d' % (
                self.fan_percent, *self._hub_rpms(),
                self.fan_percent > 0 and self.wall.settled(),
                'CLOSED' if self.mode == 'closed' else 'OPEN', self._switch_pressed()))

    def _set_fans(self, percent):
        # The Picos turn the pretend fans, so here this number is only remembered.
        if not 0 <= percent <= 100:
            self.reply('ERR,RANGE')
            return
        self.fan_percent = percent
        self.reply('OK,FAN,%d' % percent)

    def _gust(self, ms):
        get = self.world.settings.get
        if self.mode == 'gust':
            self.reply('ERR,BUSY')
        elif not get('arduino.gust_min_ms') <= ms <= get('arduino.gust_max_ms'):
            self.reply('ERR,RANGE')
        elif self.mode == 'held':
            self.reply('ERR,FLAPS_OPEN')
        elif self._switch_pressed():
            self.reply('ERR,SWITCH_STUCK')
        else:
            self.gust_id += 1
            self.gust_ms = ms
            self._open()
            self.mode = 'gust'
            self.reply('OK,GUST,%d,%d' % (self.gust_id, ms))


class PretendPico:
    """Runs some of the fans. Stops them by itself if the computer goes quiet."""

    def __init__(self, world, wall, fans, reply_to, number=1):
        self.world, self.wall, self.fans = world, wall, fans   # fans: [(row, column), ...]
        self.number = number
        self.reply = Link(world, 'usb', reply_to).send
        self.heard_us = 0
        world.every(10_000, self._check)

    def _stop(self):
        for fan in self.fans:
            self.wall.set_fan(*fan, 0)

    def _check(self):
        quiet_ms = (self.world.now_us - self.heard_us) / 1000
        running = any(self.wall.percent[fan] for fan in self.fans)
        if running and quiet_ms > self.world.settings.get('picos.stop_if_quiet_ms'):
            self._stop()
            self.reply('FAULT,QUIET')

    def receive(self, line):
        self.heard_us = self.world.now_us
        words = line.split()
        if words == ['k']:
            return
        if words == ['s']:
            on = sum(1 for fan in self.fans if self.wall.percent[fan])
            self.reply('STATUS,%d,%d' % (self.number, on))
            return
        if words == ['x']:
            self._stop()
            self.reply('OK,STOP')
        elif len(words) == 3 and words[0] == 'f' and words[2].isdigit():
            fan = next((f for f in self.fans if 'R%dC%d' % f == words[1]), None)
            if fan is None or int(words[2]) > 100:
                self.reply('ERR,RANGE')
                return
            self.wall.set_fan(*fan, int(words[2]))
            self.reply('OK,FAN,%s,%s' % (words[1], words[2]))
        else:
            self.reply('ERR,UNKNOWN_COMMAND')
