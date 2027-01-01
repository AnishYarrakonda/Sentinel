"""Flies one or two drones along their plans, and lands them if anything goes wrong.

Call step() about 50 times a second. Each step listens to the drones, tells each one
where to be, and checks the safety rules. Nothing here waits, so one slow part can't
starve a drone. It works the same with real drones (radio_drone.py) and pretend ones
(pretend.py).

Nothing takes off until take_off() is called, and only a person typing go leads to that.
"""

import contextlib
import math
import re
import signal
import threading
import time
from collections import deque

from flight.drone_clock import DroneClock
from flight.safety import STEPS, WHAT_HAPPENS, TrackingWatch, distance, find_trouble
from warning import packets

PING_EVERY_US = 200_000
STILL_HERE_EVERY_US = 200_000      # the drone lands by itself after 1 s without one
BEFORE_TAKEOFF_US = 300_000
KEEP_STOPPED_US = 3_000_000        # the firmware needs about 2 s to notice it has landed
ALONE_EXTRA_S = 4                  # landing.c may take up to 3.5 s longer
SKIP_STUCK_US = 100_000            # leave a drone alone this long after a message got stuck
CUT_TRIES = 5
ERRORS_BEFORE_SILENCE = 25         # about half a second of our own program failing
PID, KALMAN = 1, 2                 # what the firmware calls its standard controller and estimator


class DroneState:
    """Everything the computer knows about one drone."""

    def __init__(self, settings, role, name, link, plan):
        self.role, self.name, self.link, self.plan = role, name, link, plan
        self.clock = DroneClock(settings)
        self.tracking = TrackingWatch(settings.get('limits.skip_if_tracking_lost_ms') * 1000)
        self.doing = 'waiting'
        self.reading = None
        self.heard_us = 0          # when the last reading arrived
        self.goal = plan.floor_spot
        self.hold = None           # where it comes down: (x, y, height it started from)
        self.since_us = 0          # when it started what it's doing now
        self.low_since_us = None
        self.skip_until_us = 0
        self.still_here_us = None
        self.app = None            # what the landing app on the drone last said
        self.app_us = 0
        self.asked_us = None       # when the first "still here" it hasn't answered yet was sent
        self.cuts = 0
        self.problems = []
        self.farthest_m = 0.0
        self.recent = deque()      # (arrival, x, y) while it sits on the floor
        self.on_path = False

    def place(self):
        return tuple(self.reading[axis + '_m'] for axis in 'xyz')


class Flight:
    def __init__(self, settings, links, plans, now_us, say=print, keys=lambda: [], log=None,
                 command=None, on_reading=None):
        """links and plans: {'scout': ..., 'follower': ...}, or just one of them.

        command(spot, speed, now_ms) -> spot to send to the follower. Leave it out for
            the drone's own standard controller.
        on_reading(role, row) gets every reading, with the samples.csv names.
        """
        self.settings, self.now_us, self.say, self.keys = settings, now_us, say, keys
        self.log, self.command = log, command
        self.on_reading = on_reading
        self.on_packet = None          # gust_side.py: on_packet(role, data) from the warning app
        self.on_step = None            # gust_side.py: called at the end of every step
        self.more_checks = []          # functions that return more reasons not to fly
        self.drones = {role: DroneState(settings, role, link.name, link, plans[role])
                       for role, link in links.items()}
        self.took_off_us = None
        self.stopped_early = None      # why, or None
        self.over = False
        self.samples, self.events = deque(), deque()
        self._last_step_us = self._ping_us = None
        self._still_here = packets.still_here(settings)
        self._land_asked = None
        self._cut_asked = None
        self._errors = 0
        self._quiet_until_us = None    # set once our own program has given up
        self._presses = 0              # times someone pressed ENTER or Ctrl+C since go
        self._ctrl_c = deque()         # Ctrl+C presses the flight hasn't looked at yet

    # ---------- what others may ask, from any thread ----------

    @property
    def flying(self):
        return self.took_off_us is not None and not self.over

    def all_on_path(self):
        """True while every drone is flying its path and nothing is wrong."""
        return (self.flying and self.stopped_early is None and self._land_asked is None
                and all(d.doing == 'flying' and d.on_path for d in self.drones.values()))

    def land(self, why):
        """Land every drone gently."""
        self._land_asked = self._land_asked or why

    def cut(self, why):
        """Emergency only: cut every motor now. The drones drop."""
        self._cut_asked = why

    def pressed_ctrl_c(self):
        """Counts together with ENTER: the first press lands, the second cuts."""
        self._ctrl_c.append('Ctrl+C')

    def finish(self):
        """End normally, at the end of this lap."""
        seconds = self.seconds()
        for drone in self.drones.values():
            drone.plan.finish(seconds)

    def seconds(self, at_us=None):
        """Time since takeoff."""
        return ((self.now_us() if at_us is None else at_us) - self.took_off_us) / 1e6

    # ---------- before takeoff ----------

    def problems_before_takeoff(self, listened_us):
        """Everything that says "don't fly", in plain words."""
        get, now, found = self.settings.get, self.now_us(), []
        if self._land_asked:
            found.append(self._land_asked)
        for d in self.drones.values():
            def add(text):
                found.append('%s: %s' % (d.name, text))
            if not d.link.is_open():
                add('lost its radio link')
                continue
            facts = d.link.facts()
            if not facts['lighthouse_deck']:
                add('no Lighthouse deck found')
            if facts['controller'] != PID:
                add('its controller is not the standard PID')
            if facts['estimator'] != KALMAN:
                add('its position estimator is not the Kalman one Lighthouse needs')
            kp = facts['position_kp']
            if not kp or abs(1 / kp - get('flight.aim_ahead_s')) > 0.02:
                add('its position setting (posCtlPid.xKp) does not match flight.aim_ahead_s')
            while d.recent and d.recent[0][0] < now - listened_us:
                d.recent.popleft()
            wanted = listened_us / 1e6 * get('logging.drone_rate_hz')
            if d.app is None or now - d.app_us > 1_000_000:
                add('has no answer from our landing app. Without it, it drops if it loses '
                    'its radio (see warning/drone_app)')
            elif d.app[1:] != packets.STILL_HERE_LAYOUT.unpack(self._still_here)[1:]:
                add('its landing app did not take our settings')
            elif d.app[0] != packets.WATCHING:
                add('its landing app already stopped it. Turn it off and on')
            if d.reading is None or now - d.heard_us > 200_000:
                add('is not sending readings')
                continue
            if len(d.recent) < wanted * get('flight.readings_ok_share'):
                add('only %d of %d readings arrived' % (len(d.recent), wanted))
            if d.reading['flags'] & 0b01000000:
                add('is locked. Turn it off and on')
            elif d.reading['flags'] & 0b10100000:
                add('is tipped over or crashed')
            if not d.reading['battery_v'] >= get('battery.min_takeoff_v'):
                add('battery too low (%.2f V, needs %.1f V)'
                    % (d.reading['battery_v'], get('battery.min_takeoff_v')))
            if d.tracking.lost or d.tracking.gone_ms(d.reading['sender_time_us']) > 50:
                add('Lighthouse tracking is not steady')
            off = distance(d.place(), d.plan.floor_spot)
            if not off <= get('flight.start_spot_ok_m'):
                add('sits %.2f m from its start spot. Put it at x %.2f m, y %.2f m'
                    % (off, *d.plan.floor_spot[:2]))
            if not abs(d.reading['yaw_deg']) <= get('flight.start_heading_ok_deg'):
                add('is turned %.0f degrees. Point it downwind, away from the fans'
                    % d.reading['yaw_deg'])
            wander = [max(axis) - min(axis) for axis in list(zip(*d.recent))[1:]] or [math.nan]
            if not all(w <= get('flight.start_wander_ok_m') for w in wander):
                add('its position is wandering')
            if not d.clock.ready:
                add('no clock check yet')
        for check in self.more_checks:
            found += check()
        return found

    def take_off(self):
        """Call this only after a person typed go."""
        self.took_off_us = self.now_us() + BEFORE_TAKEOFF_US
        self._last_step_us = None
        for d in self.drones.values():
            d.doing = 'flying'
            self.event('takeoff', d, None, self.took_off_us)

    # ---------- one step ----------

    def step(self):
        try:
            if self._quiet_until_us is None:
                self._step()
            elif self.now_us() > self._quiet_until_us:
                self.over = True
            else:
                self._stay_quiet()
        except Exception as why:
            # A mistake in our own code shouldn't drop the drones. Try to land first.
            self._errors += 1
            if self._errors == 1:
                self.say('PROGRAM ERROR: %s: %s' % (type(why).__name__, why))
            self.land('program error')
            if self._errors >= ERRORS_BEFORE_SILENCE and self._quiet_until_us is None:
                self._go_quiet()

    def _go_quiet(self):
        """Say nothing more, so the drones land by themselves.

        This waits until they must be down, because closing the radio also sends
        "no thrust", which would drop a drone that is still in the air.
        """
        if not self.flying:
            self.over = True
            return
        self.stopped_early = self.stopped_early or 'program error'
        heights = [d.place()[2] if d.reading else math.nan for d in self.drones.values()]
        highest = max(h if math.isfinite(h) else self.settings.get('room.ceiling_m')
                      for h in heights)
        self._quiet_until_us = self.now_us() + self._alone_us(highest)
        self.say('THE PROGRAM KEEPS FAILING, so it stopped talking to the drones. They should '
                 'land by themselves. Stay clear. ENTER or Ctrl+C twice still cuts the motors.')

    def _stay_quiet(self):
        self._look_at_keys()
        if self._cut_asked:
            self._cut_all()

    def _alone_us(self, height):
        """The longest a drone can take to land by itself, from its last message on."""
        get = self.settings.get
        return 1e6 * (get('limits.land_if_radio_lost_s') + ALONE_EXTRA_S
                      + max(height, 0.0) / get('flight.land_speed_m_s'))

    def _step(self):
        now = self.now_us()
        for d in self.drones.values():
            self._listen(d)
        if self._ping_us is None or now - self._ping_us >= PING_EVERY_US:
            self._ping_us = now
            for d in self.drones.values():
                self.send(d, d.link.ping)
        if not self.over:
            for d in self.drones.values():
                if d.still_here_us is None or now - d.still_here_us >= STILL_HERE_EVERY_US:
                    if self.send(d, d.link.send_packet, self._still_here):
                        d.still_here_us = now
                        if d.asked_us is None:
                            d.asked_us = now
        if self.flying:
            self._fly(now)
        if self.on_step:
            self._outside(self.on_step)

    def _fly(self, now):
        self._look_at_keys()
        stall = get_ms(now, self._last_step_us)
        self._last_step_us = now
        if stall > self.settings.get('flight.land_if_commands_stall_ms'):
            self.land('the computer got stuck for %.1f seconds' % (stall / 1000))
        if self.seconds() > self.settings.get('flight.max_flight_s'):
            self.land('it reached the longest allowed flight time')
        if self._cut_asked:
            self._cut_all()
        if self._land_asked and self.stopped_early is None:
            self.stopped_early = self._land_asked
            self.say('LANDING: %s' % self._land_asked)
            self._land_all()
        for d in self.drones.values():
            self._steer(d)
        for d in self.drones.values():
            self._check(d)
        if all(self._finished(d) for d in self.drones.values()):
            self._end()

    def send(self, d, command, *values):
        """Send, but leave a drone alone for a moment if its last message is stuck."""
        if self.now_us() < d.skip_until_us:
            return False
        ok = command(*values)
        if not ok:
            d.skip_until_us = self.now_us() + SKIP_STUCK_US
        return ok

    def _listen(self, d):
        while d.link.echoes:
            d.clock.saw_ping(d.link.echoes.popleft())
        while d.link.packets:
            arrived, data = d.link.packets.popleft()
            landing = packets.read_landing(data)
            if landing:
                d.app, d.app_us, d.asked_us = landing, arrived, None
            elif self.on_packet:
                self._outside(self.on_packet, d.role, data)
        while d.link.readings:
            arrived, reading = d.link.readings.popleft()
            d.reading, d.heard_us = reading, arrived
            stamp = reading['sender_time_us']
            d.clock.saw_reading(stamp, arrived)
            if d.clock.problem and d.clock.problem not in d.problems:
                d.problems.append(d.clock.problem)
                self.event('clock_problem', d, stamp, None, d.clock.problem)
            change = d.tracking.look(stamp, reading['angles'])
            if change:
                # A gap starts at the last fresh angle, not when we noticed.
                self.event(change, d, d.tracking.fresh_us)
            when = d.clock.live_us(stamp)
            when = arrived if when is None else when
            if self.took_off_us is None:
                d.recent.append((arrived, reading['x_m'], reading['y_m']))
                continue
            if d.doing == 'flying':
                # Compare it with where it should have been when it took this reading.
                d.goal = d.plan.spot(self.seconds(when))
            if d.doing in ('flying', 'landing'):
                off = distance(d.place(), d.goal)
                d.farthest_m = max(d.farthest_m, off) if math.isfinite(off) else d.farthest_m
            low = reading['battery_v'] < self.settings.get('battery.land_below_v')
            d.low_since_us = (d.low_since_us or arrived) if low else None
            self._keep(d, reading, arrived, when)

    def _keep(self, d, reading, arrived, when):
        goal = d.goal if d.doing in ('flying', 'landing') else (None, None, None)
        row = {name: value for name, value in reading.items() if name not in ('flags', 'angles')}
        row |= {'gust_number': None, 'drone': d.role, 'arrival_time_shared_us': arrived,
                'command_x_m': goal[0], 'command_y_m': goal[1], 'command_z_m': goal[2],
                'wind_estimate_m_s': reading.get('wind_estimate_m_s')}
        self.samples.append(row)
        if self.on_reading:
            self._outside(self.on_reading, d.role, row | {'sender_time_shared_us': when})

    def _outside(self, function, *values):
        """Run code from another part of the project. If it fails, land."""
        try:
            return function(*values)
        except Exception as why:
            self.say('ERROR in %s: %s: %s' % (getattr(function, '__qualname__', 'a hook'),
                                              type(why).__name__, why))
            self.land('another part of the program failed')
            return None

    def _look_at_keys(self):
        """The first ENTER or Ctrl+C lands every drone. The second, whenever it comes, cuts."""
        pressed = []
        while self._ctrl_c:
            pressed.append(self._ctrl_c.popleft())
        for line in self.keys():
            if line is None:
                self.land('the keyboard was disconnected')
            elif line.endswith('\n'):        # not a half-typed line from a closed keyboard
                pressed.append('ENTER')
        for key in pressed:
            self._presses += 1
            if self._presses >= 2:
                self.cut('someone pressed ENTER or Ctrl+C twice')
            else:
                self.land('someone pressed %s. Press it again to cut the motors' % key)

    # ---------- telling a drone what to do ----------

    def _steer(self, d):
        get, now = self.settings.get, self.now_us()
        if d.doing == 'off':
            if d.cuts < CUT_TRIES and self.send(d, d.link.cut):
                d.cuts += 1
            return
        if d.doing == 'alone':
            return
        seconds = self.seconds()
        if d.doing == 'flying':
            if seconds < 0:
                return
            on_path = d.plan.on_path(seconds)
            if on_path != d.on_path:
                d.on_path = on_path
                edge = d.plan.path_start_s if on_path else d.plan.path_end_s
                self.event('path_start' if on_path else 'path_end', d, None,
                           self.took_off_us + round(edge * 1e6))
            if seconds >= d.plan.end_s:
                self._start(d, 'landing', d.plan.above)
            else:
                self.send(d, d.link.fly_to, self._aim(d, seconds))
        gone = (now - d.since_us) / 1e6
        if d.doing == 'landing':
            speed, (x, y, height) = get('flight.land_speed_m_s'), d.hold
            d.goal = (x, y, max(height - speed * gone, 0.0))
            ahead = speed * get('flight.aim_ahead_s')
            self.send(d, d.link.fly_to, (x, y, max(d.goal[2] - ahead, 0.0)))
            if gone > height / speed + 0.5:
                self._start(d, 'down')
        elif d.doing == 'level':
            speed, height = get('flight.level_land_speed_m_s'), d.hold[2]
            self.send(d, d.link.come_down_level, max(height - speed * gone, 0.0))
            if gone > height / speed + 1.0:
                self._start(d, 'down')
        elif d.doing == 'down':
            self.send(d, d.link.stop_motors)

    def _aim(self, d, seconds):
        """The spot to send, which is a little ahead of where the drone should be.

        The drone's controller only pulls toward the spot it's given, so on a moving
        path it would always trail behind. Aiming ahead cancels that.
        """
        spot, speed = d.plan.spot(seconds), d.plan.speed(seconds)
        ahead = self.settings.get('flight.aim_ahead_s')
        aim = tuple(p + v * ahead for p, v in zip(spot, speed))
        if self.command and d.role == 'follower':
            asked = self._outside(self.command, spot, speed, self.now_us() / 1000)
            most = self.settings.get('flight.max_command_shift_m')
            if asked is not None and distance(asked, spot) <= most:
                return tuple(asked)
            self.land("the follower's controller asked for a spot too far away")
        return aim

    def _start(self, d, doing, hold=None):
        """Begin coming down, or stop. Only ever moves down the list in safety.py."""
        if STEPS[doing] <= STEPS[d.doing]:
            return
        if d.on_path:
            d.on_path = False
            self.event('path_end', d, None, self.now_us())
        d.doing, d.since_us = doing, self.now_us()
        if hold is None and d.reading:
            hold = d.place()
            if not math.isfinite(hold[2]):
                hold = (*hold[:2], d.goal[2] or 0.0)
        if hold:
            d.hold = (hold[0], hold[1], max(hold[2], 0.0))
            if doing == 'landing':
                d.goal = d.hold
        self.event(doing, d, None, d.since_us)

    def _land_all(self):
        for d in self.drones.values():
            if self.seconds() < 0:
                self._start(d, 'off')         # it hasn't taken off
            elif d.reading and all(map(math.isfinite, d.place())):
                self._start(d, 'landing')
            else:
                self._start(d, 'level')

    def _cut_all(self):
        if self.stopped_early is None or 'MOTORS CUT' not in self.stopped_early:
            self.stopped_early = 'MOTORS CUT: %s' % self._cut_asked
            self.say(self.stopped_early)
        for d in self.drones.values():
            d.skip_until_us = 0
            self._start(d, 'off')
            self.send(d, d.link.cut)

    def _check(self, d):
        if d.doing in ('down', 'off', 'alone'):
            return
        trouble = find_trouble(self.settings, d, self.now_us())
        if not trouble:
            return
        what, fix = trouble
        same = re.sub(r'\d', '', what)        # say it once, even if its number changes
        if same in d.problems and STEPS[fix] <= STEPS[d.doing]:
            return
        if same not in d.problems:
            d.problems.append(same)
            place = d.place() if d.reading else (math.nan,) * 3
            self.say('PROBLEM: %s %s (at x %.2f, y %.2f, height %.2f m). %s'
                     % (d.name, what, *place, WHAT_HAPPENS[fix]))
            self.event('problem', d, None, self.now_us(), what)
        self._start(d, fix)
        self.land('%s %s' % (d.name, what))    # the plan says every drone lands

    # ---------- the end ----------

    def _finished(self, d):
        if d.doing == 'off':
            return d.cuts >= CUT_TRIES or self.now_us() - d.since_us > KEEP_STOPPED_US
        gone_us = self.now_us() - d.since_us
        if d.doing == 'alone':             # nobody can see it, so give it time to come down
            return gone_us > self._alone_us(d.hold[2])
        if d.app and d.app[0] == packets.LANDING and self.now_us() - d.app_us < 1_000_000:
            return False                   # still coming down by itself, so don't cut it
        return d.doing == 'down' and gone_us > KEEP_STOPPED_US

    def _end(self):
        """Lock the motors, so they can't spin while someone picks a drone up."""
        for d in self.drones.values():
            d.skip_until_us = 0
            self.send(d, d.link.cut)
        self.over = True
        for d in self.drones.values():
            self.say('  %s: %s, farthest from its spot %.2f m' % (
                d.name, {'down': 'landed', 'alone': 'LOST CONTACT. It should have landed by '
                         'itself. Look before you walk up to it'}.get(d.doing, 'motors off'),
                d.farthest_m))

    # ---------- the log ----------

    def event(self, event, d, sender_us=None, shared_us=None, detail=None, receiver='computer',
              gust_number=None):
        """Remember an event. d is a DroneState, or a name such as 'computer'."""
        self.events.append({
            'gust_number': gust_number, 'event': event, 'sender': getattr(d, 'role', d),
            'receiver': receiver, 'sender_time_us': sender_us,
            'sender_time_shared_us': shared_us, 'arrival_time_shared_us': self.now_us(),
            'detail': detail})

    def take_rows(self):
        """Hand over every sample and event so far, with their final shared times."""
        rows = {'samples': [], 'events': []}
        for name, waiting in (('samples', self.samples), ('events', self.events)):
            while waiting:
                row = waiting.popleft()
                if row.get('sender_time_shared_us') is None and row['sender_time_us'] is not None:
                    d = self.drones[row.get('drone') or row['sender']]
                    row['sender_time_shared_us'] = d.clock.logged_us(row['sender_time_us'])
                rows[name].append(row)
        return rows

    def write(self, rows=None):
        """Save what isn't saved yet."""
        rows = rows or self.take_rows()
        for name in ('samples', 'events'):
            for row in rows[name]:
                self.log.write(name, row)

    def write_clocks(self):
        for d in self.drones.values():
            for check in d.clock.checks:
                self.log.write('clocks', {'device': d.role} | check._asdict())


def get_ms(now_us, before_us):
    return 0.0 if before_us is None else (now_us - before_us) / 1000


@contextlib.contextmanager
def ctrl_c_lands(flight):
    """In the air, Ctrl+C goes to the flight. Before takeoff it still stops the program."""
    def pressed(*_):
        if flight.took_off_us is None:
            raise KeyboardInterrupt
        flight.pressed_ctrl_c()         # after landing this does nothing, so the log gets saved

    before = signal.signal(signal.SIGINT, pressed)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, before)


def run(flight, until=None, sleep=time.sleep):
    """Step at a steady pace until the flight is over, or until() is true."""
    period = 1e6 / flight.settings.get('flight.commands_per_s')
    while not (until() if until else flight.over):
        began = flight.now_us()
        flight.step()
        sleep(max(0.0, period - (flight.now_us() - began)) / 1e6)


def run_in_background(flight):
    """Fly on its own thread, so a slow fan wall cable can't starve the drones."""
    thread = threading.Thread(target=run, args=(flight,), name='flight')
    thread.start()
    return thread
