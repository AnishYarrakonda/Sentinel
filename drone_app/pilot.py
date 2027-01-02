"""Runs the flights for the screen. This is the part that has to keep going, so it runs in the
process Terminal started, and the web server runs in another one.

All the flying and every safety rule is in flight/. fly() there checks the drone, waits for a
person to type go, checks again and flies. This file gives it two things:

  keys      what people typed or pressed, on the page and in Terminal, in one list
  on_step   called 50 times a second, to tell the page how it's going

The page proves that it's alive by saying which picture of the flight it drew last. If that
gets older than drone_app.page_gone_s, the flight hears "the keyboard was disconnected" and
lands. That covers a page that was closed, hidden or frozen, and a web server that died.
"""

import collections
import math
import time

from drone_app import checks, setups
from drone_app.pretend import PROBLEMS, PracticeDrone, RealSpeed
from drone_app.real import NoDrone, Watcher, rows as drone_rows
from drone_app.steering import SteeredPlan, is_number
from flight import two_marks
from flight.fly_path import fly, say
from flight.safety import distance
from shared.gust_log import RunLog, next_run_name
from shared.settings import SettingUnknown, SettingWrong, load

DOING = {'waiting': 'On the ground', 'flying': 'Flying', 'landing': 'Landing gently',
         'level': 'Coming down level. It may slide', 'down': 'Down. Motors stopping',
         'off': 'Motors off', 'alone': 'No radio. It should land by itself'}
LATEST_S = 1.0                     # the base station bars show this much time
PAGE_GONE = 'the page was closed, hidden or frozen'
DRAGGED_DOWN = 'someone dragged it down to the floor'


class Cancelled(Exception):
    """Someone pressed Cancel before takeoff."""


class Pilot:
    def __init__(self, tell, keyboard, out='flight_logs', world=RealSpeed, clock=time.monotonic,
                 radio=None, quick=False):
        """tell(kind, data) sends 'info' or 'frame' to the page, and must never wait.
        keyboard() gives the lines typed in Terminal. None means it's gone.
        radio is real.Radio() for a real drone. Without it, every drone is pretend."""
        self.tell, self.keyboard, self.out = tell, keyboard, out
        self.world, self.clock, self.radio = world, clock, radio
        self.quick = quick and radio is None  # a pretend drone may fly faster than the real one
        self.watcher = None                   # the connected real drone, while it's not flying
        self.looked_at = -math.inf
        settings = load()
        self.page_gone_s = settings.get('drone_app.page_gone_s')
        self.inbox = collections.deque()      # (what, data) from the page, filled by a thread
        self.sent = collections.deque(maxlen=500)       # (number, when) of the newest frames
        self.drawn_at = -math.inf             # when the newest picture the page drew was sent
        self.number = 0
        self.cancelled = self.terminal_gone = self.link_gone = False
        self.flight = self.drone = None
        self.asking = False
        self.armed_at = None                  # Free flight: go was typed, now someone may drag it up
        self.drag_up_m = settings.get('drone_app.drag_up_m')
        self.drag_down_m = settings.get('drone_app.drag_down_m')
        self.drag_wait_s = settings.get('drone_app.drag_wait_s')
        self.problems = []
        self.press_ms = []                    # from each press on the page until the flight had it
        self.info = {
            'stage': 'ready', 'words': [], 'checks': [], 'presses': 0, 'why': '', 'result': None,
            'plan': None, 'can_steer': True, 'can_rise': False, 'live': [], 'listen_s': settings.get(
                'flight.listen_s') + 1, 'drag_wait_s': self.drag_wait_s, 'drag_up_m': self.drag_up_m,
            'real': radio is not None, 'link': {'state': 'off', 'name': '', 'text': ''},
            'options': setups.options(settings, radio is not None, self.quick) | {
                'problems': [] if radio else [{'id': i, 'name': n} for i, n in PROBLEMS.items()]},
            'limits': {'off_m': settings.get('limits.land_if_off_spot_m'),
                       'battery_go': settings.get('battery.min_takeoff_v'),
                       'battery_land': settings.get('battery.land_below_v')}}

    # ---------- from the page. These run on the thread that listens to the web server ----------

    def hear(self, what, data):
        if what == 'drawn':
            for number, when in reversed(self.sent):
                if number <= data:
                    self.drawn_at = max(self.drawn_at, when)
                    break
        elif what == 'hello':                 # a page opened and needs to know everything
            self.show()
        else:
            if what in ('cancel', 'back'):
                self.cancelled = True
            self.inbox.append((what, data))

    # ---------- to the page ----------

    def show(self, **news):
        self.info = self.info | news
        self.tell('info', self.info)

    def say(self, text):
        say(text)
        self.show(words=self.info['words'] + [text.strip()])

    # ---------- between flights ----------

    def work(self):
        """Until someone closes the app. Nothing here starts a flight by itself."""
        self.show()
        while not (self.terminal_gone or self.link_gone):
            self.terminal()                   # words typed now aren't an answer to anything
            self.watch()
            if not self.inbox:
                time.sleep(0.02)
                continue
            what, data = self.inbox.popleft()
            if what == 'check' and self.info['stage'] in ('ready', 'blocked'):
                self.one_flight(data.get('setup') or {}, data.get('problem') or '')
            elif what == 'connect' and self.info['stage'] == 'ready':
                self.connect(data.get('drone'))
            elif what == 'disconnect' and self.info['stage'] == 'ready':
                self.disconnect()
            elif what in ('cancel', 'back') and self.info['stage'] != 'ready':
                self.show(stage='ready', words=[], checks=[], why='', result=None)

    def terminal(self):
        lines = self.keyboard()
        self.terminal_gone |= None in lines
        return lines

    # ---------- a real drone on the floor ----------

    def connect(self, name):
        if not self.radio or name not in setups.DRONES:
            return
        self.disconnect()                     # never two at once
        settings = two_marks.choose_settings(False, name)
        self.show(link={'state': 'connecting', 'name': name, 'text':
                        'Connecting to %s. This can take up to 40 seconds.' % name})
        say('Connecting to %s...' % name)
        try:
            link = self.radio.connect(name, settings)
        except NoDrone as why:
            say(str(why))
            return self.show(link={'state': 'off', 'name': name, 'text': str(why)})
        self.watcher = Watcher(link, settings, self.radio.now_us)
        say('Connected to %s. Nothing spins.' % name)
        self.show(link={'state': 'on', 'name': name, 'text': 'Connected to %s' % name})

    def disconnect(self, why=''):
        """Closing the radio also sends "no thrust", so never call this with a drone in the air."""
        if self.watcher:
            link, self.watcher = self.watcher.link, None
            link.close()
            say('Disconnected from %s. %s' % (link.name, why))
            self.show(link={'state': 'off', 'name': link.name, 'text': why})

    def watch(self):
        """Between flights: read the connected drone and show it, 10 times a second."""
        watcher = self.watcher
        if not watcher:
            return
        if not watcher.link.is_open():
            return self.disconnect('%s lost its radio link. Turn it off and on, then connect again.'
                                   % watcher.link.name)
        watcher.look()
        state = 'quiet' if watcher.quiet() else 'on'
        if state != self.info['link']['state']:
            self.show(link=self.info['link'] | {'state': state, 'text': (
                'Connected to %s' if state == 'on' else
                "%s is connected, but it isn't sending readings") % watcher.link.name})
        if state == 'quiet' or not watcher.reading or self.clock() - self.looked_at < 0.1:
            return
        self.looked_at = self.clock()
        place = [watcher.reading[axis + '_m'] for axis in 'xyz']
        self.picture({
            'at': time.monotonic() * 1000, 'stage': self.info['stage'], 'doing': DOING['waiting'],
            't': 0.0, 'end': 1.0, 'g': None, 'off': 0.0, 'shift': [0.0] * 3, 'live': {},
            'p': self.known(place), 'yaw': self.number_or(watcher.reading['yaw_deg']),
            'lean': self.lean(watcher.reading),
            'v': watcher.reading['battery_v'], 's': station_shares(watcher.tracking),
            'gap': 0.0, 'rate': 0.0, 'drone': drone_rows(
                watcher.settings, watcher.link.name, watcher.reading, watcher.tracking,
                watcher.now_us() - watcher.app_us < 1_000_000)})

    def known(self, place):
        """JSON has no NaN. A number the drone doesn't know stays where it was."""
        self.last_place = [self.number_or(v, old) for v, old in
                           zip(place, getattr(self, 'last_place', [0.0] * 3))]
        return self.last_place

    def lean(self, reading):
        return [round(self.number_or(reading[name]), 1) for name in ('roll_deg', 'pitch_deg')]

    @staticmethod
    def number_or(value, other=0.0):
        return value if math.isfinite(value) else other

    def picture(self, frame):
        self.number += 1
        self.sent.append((self.number, self.clock()))
        self.tell('frame', {'n': self.number} | frame)

    # ---------- one flight ----------

    def one_flight(self, setup, problem):
        self.cancelled, self.asking, self.flight, self.problems = False, False, None, []
        self.noted, self.press_ms, self.steps = False, [], collections.deque(maxlen=51)
        self.longest_gap_ms = 0.0
        self.free, self.armed_at, self.not_flying = False, None, 'Not flying. Nobody typed go'
        real = self.radio is not None
        try:
            ready = setups.build(setup, real, self.quick)
            if real and not (self.watcher and self.watcher.link.name == setup['drone']):
                raise SettingWrong('Connect %s first' % setup['drone'])
            wrong = setups.problems(ready)
            if wrong:
                raise SettingWrong("This flight doesn't fit: " + '. '.join(wrong))
            world = self.radio if real else self.world()
            # The flight gets the same plan, but one that a person can move while it's flown.
            plan = self.plan = SteeredPlan(ready)
            if real:
                self.drone = self.watcher.link
                for waiting in (self.drone.readings, self.drone.packets, self.drone.echoes):
                    waiting.clear()           # the flight only counts what comes from now on
            else:
                self.drone = PracticeDrone(world, 'Pretend ' + setup['drone'],
                                           ready.plan.floor_spot, ready.settings, problem)
            self.free, self.can_steer = ready.free, ready.free or not real
            self.show(stage='listening', words=[], checks=[], presses=0, why='', result=None,
                      plan=setups.picture(ready), can_steer=self.can_steer, can_rise=plan.can_rise,
                      live=plan.sliders())
            say('PRACTICE. This flight does not count as data.' if real else
                'PRETEND DRONE. This only tests code. It is not a result.')

            def sleep(seconds):
                # Only before takeoff. In the air, stopping always goes through the flight.
                if self.cancelled and self.flight.took_off_us is None:
                    raise Cancelled
                world.sleep(seconds)
            with RunLog(self.out, next_run_name(self.out, ready.label), ready.settings) as log:
                flight = fly(ready.settings, {'follower': plan}, {'follower': self.drone}, world.now_us,
                             sleep, self, log, self.kind(ready.kind))
                if flight:
                    rows = list(flight.samples)
                    flight.write()
                    flight.write_clocks()
        except Cancelled:
            say('Not flying. Someone pressed Cancel.')
            return self.show(stage='ready', words=[], checks=[])
        except (SettingUnknown, SettingWrong, ValueError, OSError) as why:
            say(str(why))
            return self.show(stage='blocked', checks=[], why=str(why))
        if not flight:
            return self.show(stage='blocked', checks=checks.explain(self.problems, real)
                             if self.problems else [], why=self.not_flying)
        self.show(stage='over', result=self.result(ready, flight, rows, log.folder))
        if real:                              # it's down and its motors are locked
            self.disconnect('Turn %s off and on, then connect again.' % setup['drone'])

    def kind(self, flight_class):
        """The flight from flight/, with the page listening in. It changes no rule."""
        def make(*args):
            self.flight = flight = flight_class(*args)
            check = flight.problems_before_takeoff

            def watched(listened_us):
                self.problems = check(listened_us)
                return self.problems
            flight.problems_before_takeoff = watched
            flight.more_checks.append(self.other_problems)
            flight.say, flight.on_step = self.say, self.on_step
            d = flight.drones['follower']
            if not isinstance(d.tracking, two_marks.StationWatch):    # the same rule, and it
                d.tracking = two_marks.StationWatch(                  # knows both stations apart
                    d.tracking.limit_us, flight.settings.get('flight.listen_s'))
            return flight
        return make

    def other_problems(self):
        found = []
        if self.page_age_s() > self.page_gone_s:
            found.append('this page is not in view')
        if self.terminal_gone:
            found.append('the Terminal window that started the app is gone')
        if self.radio and self.flight.settings.get('drone_app.real_flights_allowed') is not True:
            found.append('real flights are switched off')
        return found

    def page_age_s(self):
        return self.clock() - self.drawn_at

    # ---------- what people typed and pressed. fly() calls these ----------

    def asked(self):
        self.asking = True
        self.show(stage='asking', checks=checks.explain([], self.radio is not None))

    def __call__(self):
        """Every line since last time. A press anywhere is an empty line, like ENTER in
        Terminal, so they all count together: the first one lands, the second one cuts."""
        lines = self.terminal()
        if self.free and self.asking and not self.flight.flying:
            return self.go_then_lift(lines)
        while self.inbox:
            what, data = self.inbox.popleft()
            if what == 'press':
                lines.append('\n')
                if isinstance(data.get('at'), (int, float)):
                    self.press_ms.append(time.time() * 1000 - data['at'])
            elif what == 'line':
                lines.append(str(data.get('text', ''))[:20].replace('\n', ' ') + '\n')
            elif what == 'steer' and self.flight.flying and self.can_steer:
                height = data.get('height')
                if self.free and data.get('dragged') is True and is_number(height) \
                        and height < self.drag_down_m:
                    self.flight.land(DRAGGED_DOWN)
                else:
                    self.plan.steer(data, self.flight.seconds())
        if self.flight.flying and self.page_age_s() > self.page_gone_s:
            self.flight.land(PAGE_GONE)       # the same as the next line, but says why
            lines.append(None)
        return lines

    def go_then_lift(self, lines):
        """Free flight, before takeoff. fly() is waiting for one line, and only 'go' flies. This
        keeps a typed go back until someone drags the drone up, and then hands it over. fly()
        checks everything again before the motors start.

        Anything else that is typed or pressed, or no drag in time, throws the go away."""
        said = [('line', line) for line in lines]
        while self.inbox:
            what, data = self.inbox.popleft()
            if what == 'press':
                said.append(('line', '\n'))
            elif what == 'line':
                said.append(('line', str(data.get('text', ''))[:20].replace('\n', ' ')))
            elif what == 'lift':
                said.append((what, data.get('height')))
        lifted = False
        for what, value in said:
            if what == 'line':
                if value is None:
                    return [None]
                if self.armed_at is None and value.strip().lower() == 'go':
                    self.armed_at = self.clock()
                    self.show(stage='armed')
                    continue
                if self.armed_at is not None:
                    self.not_flying = 'Not flying. Something was typed or pressed before it was dragged up'
                return ['no\n']
            lifted |= self.armed_at is not None and is_number(value) and value >= self.drag_up_m
        if self.armed_at is None:
            return []
        if self.clock() - self.armed_at > self.drag_wait_s:
            self.not_flying = 'Not flying. Nobody dragged it up within %g seconds' % self.drag_wait_s
            return ['no\n']
        return ['go\n'] if lifted else []

    # ---------- 50 times a second ----------

    def on_step(self):
        flight, d = self.flight, self.flight.drones['follower']
        now = time.monotonic()
        if flight.flying and self.steps:
            self.longest_gap_ms = max(self.longest_gap_ms, 1000 * (now - self.steps[-1]))
        self.steps.append(now)
        if flight.flying:
            if not self.radio:
                self.drone.after(flight.seconds())
            if d.doing == 'flying':
                self.plan.advance(flight.seconds())
                if self.plan.steered and not self.noted:
                    self.noted = True         # the log says that a person moved the target
                    flight.event('steered', d, None, flight.now_us())
        stage = self.info['stage']
        if flight.flying:
            stage = 'flying' if d.doing == 'flying' else 'landing'
        if (stage, flight._presses) != (self.info['stage'], self.info['presses']):
            self.show(stage=stage, presses=flight._presses)
        self.picture(self.frame(flight, d, stage))

    def frame(self, flight, d, stage):
        frame = {'at': time.monotonic() * 1000, 'stage': stage,
                 'doing': DOING[d.doing], 't': flight.seconds() if flight.flying else 0.0,
                 'end': d.plan.end_s, 'p': [*d.plan.floor_spot], 'g': None, 'off': 0.0,
                 'yaw': 0.0, 'lean': [0.0, 0.0], 'v': 0.0, 's': station_shares(d.tracking), 'shift': list(self.plan.shift),
                 'live': self.plan.now(),
                 'gap': self.longest_gap_ms, 'rate': 0.0}
        if len(self.steps) > 1:
            frame['rate'] = (len(self.steps) - 1) / (self.steps[-1] - self.steps[0])
        if d.reading:
            place = d.place()
            frame |= {'p': self.known(place), 'yaw': self.number_or(d.reading['yaw_deg']),
                      'lean': self.lean(d.reading),
                      'v': d.reading['battery_v']}
            if d.doing in ('flying', 'landing') and flight.flying:
                off = distance(place, d.goal)      # empty is a question mark on the page
                frame |= {'g': list(d.goal), 'off': off if math.isfinite(off) else None}
        return frame

    # ---------- afterwards ----------

    def result(self, ready, flight, rows, folder):
        d = flight.drones['follower']
        early = flight.stopped_early
        numbers = [['Time in the air', '%.0f s' % flight.seconds(d.since_us)],
                   ['Farthest off its spot', '%.0f cm' % (100 * d.farthest_m)],
                   ['Battery at the end', '%.2f V' % d.reading['battery_v']]]
        if self.press_ms:
            numbers.append(['Your press took', '%.0f ms' % max(self.press_ms)])
        dragged = early == DRAGGED_DOWN
        lines = ['Ended early: %s' % early.split('. Press it')[0]] if early and not dragged else []
        if ready.kind is two_marks.MarksFlight:
            lines += two_marks.signal_report(flight)
            if not early and not self.free:
                lines += two_marks.landing_report(rows, d.plan)
        if self.radio:
            lines += two_marks.motor_report(rows, d.plan)
        lines.append('Saved in %s' % folder)
        for line in lines:
            say(line)
        title = 'You landed it' if dragged else \
            ('Time was up. It landed' if self.free else 'Flew it all') if not early else \
            'Motors cut. It dropped' if 'MOTORS CUT' in early else 'Landed early'
        return {'title': title, 'numbers': numbers, 'lines': lines}


def station_shares(watch):
    """How much of the last second each base station was heard, from 0 to 1."""
    pieces = list(watch.pieces)[:-1][-round(LATEST_S * 1e6 / watch.PIECE_US):]
    return [sum(piece[1 + n] for piece in pieces) / len(pieces) if pieces else 0.0
            for n in (0, 1)]
