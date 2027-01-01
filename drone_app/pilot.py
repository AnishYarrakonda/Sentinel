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
from drone_app.steering import SteeredPlan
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


class Cancelled(Exception):
    """Someone pressed Cancel before takeoff."""


class Pilot:
    def __init__(self, tell, keyboard, out='flight_logs', world=RealSpeed, clock=time.monotonic):
        """tell(kind, data) sends 'info' or 'frame' to the page, and must never wait.
        keyboard() gives the lines typed in Terminal. None means it's gone."""
        self.tell, self.keyboard, self.out = tell, keyboard, out
        self.world, self.clock = world, clock
        settings = load()
        self.page_gone_s = settings.get('drone_app.page_gone_s')
        self.inbox = collections.deque()      # (what, data) from the page, filled by a thread
        self.sent = collections.deque(maxlen=500)       # (number, when) of the newest frames
        self.drawn_at = -math.inf             # when the newest picture the page drew was sent
        self.number = 0
        self.cancelled = self.terminal_gone = self.link_gone = False
        self.flight = self.drone = None
        self.asking = False
        self.problems = []
        self.press_ms = []                    # from each press on the page until the flight had it
        self.info = {
            'stage': 'ready', 'words': [], 'checks': [], 'presses': 0, 'why': '', 'result': None,
            'plan': None, 'can_steer': True, 'can_rise': False, 'live': [], 'listen_s': settings.get(
                'flight.listen_s') + 1,
            'options': setups.options(settings) | {
                'problems': [{'id': i, 'name': n} for i, n in PROBLEMS.items()]},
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
            if not self.inbox:
                time.sleep(0.02)
                continue
            what, data = self.inbox.popleft()
            if what == 'check' and self.info['stage'] in ('ready', 'blocked'):
                self.one_flight(data.get('setup') or {}, data.get('problem') or '')
            elif what in ('cancel', 'back') and self.info['stage'] != 'ready':
                self.show(stage='ready', words=[], checks=[], why='', result=None)

    def terminal(self):
        lines = self.keyboard()
        self.terminal_gone |= None in lines
        return lines

    # ---------- one flight ----------

    def one_flight(self, setup, problem):
        self.cancelled, self.asking, self.flight, self.problems = False, False, None, []
        self.noted, self.press_ms, self.steps = False, [], collections.deque(maxlen=51)
        self.longest_gap_ms = 0.0
        try:
            ready = setups.build(setup)
            wrong = setups.problems(ready)
            if wrong:
                raise SettingWrong("This flight doesn't fit: " + '. '.join(wrong))
            world = self.world()
            # The flight gets the same plan, but one that a person can move while it's flown.
            plan = self.plan = SteeredPlan(ready)
            self.drone = PracticeDrone(world, 'Pretend ' + setup['drone'], ready.plan.floor_spot,
                                       ready.settings, problem)
            self.show(stage='listening', words=[], checks=[], presses=0, why='', result=None,
                      plan=setups.picture(ready), can_steer=True, can_rise=plan.can_rise,
                      live=plan.sliders())
            say('PRETEND DRONE. This only tests code. It is not a result.')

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
            return self.show(stage='blocked', checks=checks.explain(self.problems)
                             if self.problems else [], why="Not flying. Nobody typed go")
        return self.show(stage='over', result=self.result(ready, flight, rows, log.folder))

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
        return found

    def page_age_s(self):
        return self.clock() - self.drawn_at

    # ---------- what people typed and pressed. fly() calls these ----------

    def asked(self):
        self.asking = True
        self.show(stage='asking', checks=checks.explain([]))

    def __call__(self):
        """Every line since last time. A press anywhere is an empty line, like ENTER in
        Terminal, so they all count together: the first one lands, the second one cuts."""
        lines = self.terminal()
        while self.inbox:
            what, data = self.inbox.popleft()
            if what == 'press':
                lines.append('\n')
                if isinstance(data.get('at'), (int, float)):
                    self.press_ms.append(time.time() * 1000 - data['at'])
            elif what == 'line':
                lines.append(str(data.get('text', ''))[:20].replace('\n', ' ') + '\n')
            elif what == 'steer' and self.flight.flying:
                self.plan.steer(data, self.flight.seconds())
        if self.flight.flying and self.page_age_s() > self.page_gone_s:
            self.flight.land(PAGE_GONE)       # the same as the next line, but says why
            lines.append(None)
        return lines

    # ---------- 50 times a second ----------

    def on_step(self):
        flight, d = self.flight, self.flight.drones['follower']
        now = time.monotonic()
        if flight.flying and self.steps:
            self.longest_gap_ms = max(self.longest_gap_ms, 1000 * (now - self.steps[-1]))
        self.steps.append(now)
        if flight.flying:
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
        self.number += 1
        self.sent.append((self.number, self.clock()))
        self.tell('frame', self.frame(flight, d, stage))

    def frame(self, flight, d, stage):
        frame = {'n': self.number, 'at': time.monotonic() * 1000, 'stage': stage,
                 'doing': DOING[d.doing], 't': flight.seconds() if flight.flying else 0.0,
                 'end': d.plan.end_s, 'p': [*d.plan.floor_spot], 'g': None, 'off': 0.0,
                 'yaw': 0.0, 'v': 0.0, 's': station_shares(d.tracking), 'shift': list(self.plan.shift),
                 'live': self.plan.now(),
                 'gap': self.longest_gap_ms, 'rate': 0.0}
        if len(self.steps) > 1:
            frame['rate'] = (len(self.steps) - 1) / (self.steps[-1] - self.steps[0])
        if d.reading:
            place = d.place()
            # JSON has no NaN. A number the drone doesn't know stays where it was, and "off" is
            # empty, which the page shows as a question mark.
            self.last_place = [v if math.isfinite(v) else old for v, old in
                               zip(place, getattr(self, 'last_place', frame['p']))]
            frame |= {'p': self.last_place, 'yaw': d.reading['yaw_deg'],
                      'v': d.reading['battery_v']}
            if d.doing in ('flying', 'landing') and flight.flying:
                off = distance(place, d.goal)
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
        lines = ['Ended early: %s' % early.split('. Press it')[0]] if early else []
        if ready.kind is two_marks.MarksFlight:
            lines += two_marks.signal_report(flight)
            if not early:
                lines += two_marks.landing_report(rows, d.plan)
        lines.append('Saved in %s' % folder)
        for line in lines:
            say(line)
        title = 'Flew it all' if not early else \
            'Motors cut. It dropped' if 'MOTORS CUT' in early else 'Landed early'
        return {'title': title, 'numbers': numbers, 'lines': lines}


def station_shares(watch):
    """How much of the last second each base station was heard, from 0 to 1."""
    pieces = list(watch.pieces)[:-1][-round(LATEST_S * 1e6 / watch.PIECE_US):]
    return [sum(piece[1 + n] for piece in pieces) / len(pieces) if pieces else 0.0
            for n in (0, 1)]
