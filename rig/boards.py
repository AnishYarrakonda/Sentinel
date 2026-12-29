"""Talks to the Arduino and the 3 Picos, and stops them all at once.

This file doesn't know if the boards are real or pretend. Each board is a name
plus a send(line) function, and every line a board says comes in through heard().

What keeps things safe:
  - Every board gets a message 4 times a second. If the computer freezes or a
    cable comes out, the board notices and stops by itself after 1 second.
  - If a board goes quiet, restarts, says ERR or says FAULT, heard() and beat()
    raise StopNow. Whoever runs the session then calls stop_everything().
"""

import re

from rig.patterns import fans_by_pico

ARDUINO = 'arduino'


class StopNow(Exception):
    """Something is wrong, or a person pressed ENTER. Stop every board."""


class Board:
    def __init__(self, name, send, now_us):
        self.name, self.send = name, send
        self.heard_us = now_us
        self.confirmed_stop = False


class Rig:
    def __init__(self, settings, time, strict=True, on_line=None):
        """time has now_us, after(), every() and run_for(). strict=False is for the bench
        program: there, a typing mistake shouldn't stop everything."""
        self.settings, self.time, self.strict = settings, time, strict
        self.on_line = on_line or (lambda board, line: None)
        self.boards = {}
        self.stopping = False
        self.watching = False           # True: a quiet board is a reason to stop
        self.wanted = {}                # fan -> percent, what we asked for
        self.confirmed = {}             # fan -> percent, what the Picos said back
        self.changed_us = 0
        self.speeds = []                # (when, [hub 1, 2 and 3 rpm])
        self.asked, self.answers = [], []
        self.gust_running = False
        self.gust_line = None           # (id, ms, open, switch, close) of the last gust
        self.on_wind = None             # gets every wind sensor reading, for the log only
        self.on_switch = None           # set ONLY for a reference gust, see session.py
        time.every(settings.get('picos.keep_alive_every_ms') * 1000, self.beat)

    # ---------- the boards ----------

    def attach(self, name, send):
        self.boards[name] = Board(name, send, self.time.now_us)

    def tell(self, name, line):
        board = self.boards[name]
        try:
            board.send(line)
        except Exception as why:        # an unplugged cable, for example
            if not self.stopping:
                raise StopNow('could not talk to the %s: %s' % (name, why))

    def picos(self):
        return [name for name in self.boards if name != ARDUINO]

    def start_watching(self):
        for board in self.boards.values():
            board.heard_us = self.time.now_us
        self.watching = True

    def beat(self):
        """4 times a second: say hello to every board, and check that all still answer."""
        if self.stopping:
            return                      # silence helps now: a board that missed the stop stops itself
        limit_us = self.settings.get('picos.stop_if_quiet_ms') * 1000
        for name, board in self.boards.items():
            # During a gust the Arduino only gets "k", which needs no answer, so
            # a status line can't get in the way of the flap switch message.
            in_gust = name == ARDUINO and self.gust_running
            self.tell(name, 'k' if in_gust else 's')
            quiet = self.time.now_us - board.heard_us > limit_us
            if quiet and self.watching and not in_gust:
                raise StopNow('the %s stopped answering' % name)

    def heard(self, name, line):
        """Every line from every board ends up here."""
        board = self.boards[name]
        board.heard_us = self.time.now_us
        if line.startswith('WIND,'):
            self.wind_line(line)
            return
        self.on_line(name, line)
        tag, *rest = line.split(',')
        if line == 'OK,STOP':
            board.confirmed_stop = True
        elif line.startswith('OK,TIME,') and self.asked:
            self.answers.append((self.asked.pop(0), int(rest[1]), self.time.now_us))
        elif line.startswith('OK,FAN,R'):
            self.confirmed[rest[1]] = int(rest[2])
        elif tag == 'STATUS' and name == ARDUINO:
            self.speeds.append((self.time.now_us, [int(rpm) for rpm in rest[1:4]]))
            del self.speeds[:-200]
        elif line.startswith('EVT,SWITCH,') and self.on_switch:
            self.on_switch(int(rest[1]))
        elif tag == 'GUST':
            self.gust_line = tuple(int(value) for value in rest)
            self.gust_running = False
        elif self.stopping or not self.strict:
            return
        elif tag in ('ERR', 'FAULT'):
            raise StopNow('the %s said %s' % (name, line))
        elif tag == 'INFO' and line.endswith('ready') and self.watching:
            raise StopNow('the %s restarted' % name)

    def wind_line(self, line):
        """100 a second. A damaged one is skipped: a lost reading is no reason to stop."""
        try:
            device_us, out, temperature = (int(value) for value in line.split(',')[1:])
        except ValueError:
            return
        if self.on_wind:
            self.on_wind(device_us, out, temperature, self.time.now_us)

    # ---------- stop ----------

    def stop_everything(self):
        """Send stop to every board. Returns the boards that did not confirm it.

        A board that can't hear us stops by itself after 1 second, but only a
        confirmed stop is certain. For the others: fan power switch OFF.
        """
        self.stopping = True
        self.on_switch = None
        for board in self.boards.values():
            board.confirmed_stop = False
        for _ in range(4):
            missing = [name for name, board in self.boards.items() if not board.confirmed_stop]
            for name in missing:
                self.tell(name, 'x')
            if missing:
                try:
                    self.time.run_for(200_000)
                except (Exception, KeyboardInterrupt):
                    pass                # nothing may get in the way of stopping
        self.wanted = {fan: 0 for fan in self.wanted}
        return [name for name, board in self.boards.items() if not board.confirmed_stop]

    def person_stops(self, _=None):
        """Someone pressed ENTER. A second press must not disturb the stopping."""
        if not self.stopping:
            raise StopNow('someone pressed ENTER')

    # ---------- fans ----------

    def set_fans(self, speeds):
        """Set every fan and wait until each board has said yes."""
        if speeds == self.wanted:
            return
        self.wanted, self.confirmed = dict(speeds), {}
        self.changed_us, self.speeds = self.time.now_us, []
        if self.settings.get('fans.speed_from') == 'hubs':
            percents = set(speeds.values())
            if len(percents) != 1:
                raise StopNow('the hubs give every fan the same speed, so this pattern '
                              'needs the Picos')
            self.tell(ARDUINO, 'f %d' % percents.pop())
            return                      # a refused speed comes back as ERR, which stops us
        for number, fans in fans_by_pico(self.settings).items():
            for fan in fans:
                if fan in speeds:
                    self.tell('pico %d' % number, 'f %s %d' % (fan, speeds[fan]))
        for _ in range(20):
            if self.confirmed == self.wanted:
                return
            self.time.run_for(50_000)
        raise StopNow('not every fan speed was confirmed')

    def hub_speeds(self):
        return self.speeds[-1][1] if self.speeds else [None] * 3

    def fans_steady(self):
        """True once the fans had time to change and every hub shows a steady speed.

        Each hub only reports one fan. If that fan is off in this pattern, its
        speed has to be 0, and the waiting time is the only check on the others.
        """
        get, now = self.settings.get, self.time.now_us
        window_us = get('fans.steady_window_s') * 1e6
        if now - self.changed_us < get('fans.settle_s') * 1e6 + window_us:
            return False
        recent = [speeds for when, speeds in self.speeds if when >= now - window_us]
        if not recent:
            return False
        for hub, fan in enumerate(get('fans.hub_speed_fans')):
            speeds = [row[hub] for row in recent]
            average = sum(speeds) / len(speeds)
            if not self.wanted.get(fan):
                if average > 0:
                    return False
            elif average == 0 or any(abs(speed - average) > average / 100
                                     * get('fans.steady_within_percent') for speed in speeds):
                return False
        return True

    # ---------- clock and gust ----------

    def ask_time(self, clock_match):
        """One clock check of the Arduino. Returns the row for clocks.csv."""
        self.asked, self.answers = [], []
        for _ in range(self.settings.get('clocks.round_trips')):
            self.asked.append(self.time.now_us)
            self.tell(ARDUINO, 't')
            self.time.run_for(20_000)
        if not self.answers:
            raise StopNow('the arduino did not say what time it is')
        try:
            check = clock_match.add(self.answers)
        except ValueError as why:
            raise StopNow('clock check: %s' % why)
        return {'device': ARDUINO} | check._asdict()

    def start_gust(self, open_ms):
        self.gust_line, self.gust_running = None, True
        self.tell(ARDUINO, 'g %d' % open_ms)


def opening_ms(settings, gust_line):
    """How long the flaps took to open fully, or None if the switch never closed."""
    _, _, opened, switch, _ = gust_line
    if switch == -1:
        return None
    return (switch - opened) % settings.get('arduino.clock_wraps_at_us') / 1000


def which_board(line):
    """Tell from a STATUS line which board this is. None if it isn't one of ours."""
    if re.fullmatch(r'STATUS(,\d+){5},(OPEN|CLOSED),[01]', line):
        return ARDUINO
    pico = re.fullmatch(r'STATUS,([1-3]),\d+', line)
    return 'pico ' + pico[1] if pico else None
