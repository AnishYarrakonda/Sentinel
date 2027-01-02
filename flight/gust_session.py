"""One flight with gusts: the fan wall, both drones, the warning and the controller together.

    python -m flight.gust_session --gusts 6             pretend. Nothing moves
    python -m flight.gust_session --real --plan gust_plans/main.json

A real session refuses to start while the fan wall is on its safety hold, before the
Phase 0 page is approved, or while any number it needs is unknown.

Who does what:
    rig/session.py       fans, random wait, flaps, one row per gust
    flight/flight.py     flies both drones and lands them if anything is wrong
    flight/gust_side.py  carries the warning, and marks gusts that break a rule
    control/follower.py  the follower's controller for this test

If the drones have to land, the fans stop and the flaps close. If the fan wall has a
problem, the drones land. The next flight goes on where the plan stopped.
"""

import argparse
import json
import math
import os
import signal
import tempfile
import threading

from control.follower import FollowerController
from control.freeze import NotFrozen, check_ready_to_fly
from control.learning import load_fitted
from control.pid import check_drone_pid, command_to_send
from flight.flight import Flight, ctrl_c_lands, run_in_background
from flight.fly_path import Keyboard, PretendKeys, ask_to_fly, say
from flight.gust_side import GustSide, check_gust_run
from flight.paths import make_plans
from flight.room_check import room_problems
from rig.boards import StopNow
from rig.plan import GustPlan, make_plan
from rig.session import GustRunner, check_before_start, settings_for
from rig.wind_sensor import sensor_spot
from shared.coordinates import flap_distance_from_x, follower_spot, scout_spot
from shared.gust_log import RunLog, next_run_name
from shared.settings import (PATHS, SettingUnknown, SettingWrong, check_src_allows,
                             controller_and_warning, load)

LOOK_US = 50_000
BOTH = ('scout', 'follower')
LABELS = {'practice': 'Practice-gusts', 'calibration': 'Phase0-gusts', 'main': 'Main-gusts'}


class GustDrones(GustSide):
    """GustSide, plus the right controller for each gust.

    After every gust the controller goes back to its start, at the same moment in every
    test. Once its old lean has faded out, the next test's controller takes over. That is
    before the random wait, so it says nothing about when the flaps will open.
    """

    def __init__(self, flight, fitted, used_for='flight', phase_0=False):
        super().__init__(flight, self._warned, phase_0)
        self.used_for, self.fitted = used_for, fitted
        self.controller = None
        self.reset_ms = None
        # The rig resets the controller while the flight's thread is still using it.
        self.lock = threading.Lock()
        flight.command, flight.on_reading = self._command, self._reading

    def get_ready(self, gust):
        if self.gust is None or self.gust['gust_number'] != gust['gust_number']:
            now = self.flight.now_us() / 1000
            if self.reset_ms is not None and (
                    now - self.reset_ms < self.settings.get('learning.fade_ms')):
                return False
            own = settings_for(self.settings, gust | {
                'block_number': self.settings.get('run.block_number')})
            controller = FollowerController(
                own, self.fitted if controller_and_warning(own)[0] == 'learning' else None,
                self._note_controller)
            with self.lock:
                self.controller = controller
        return super().get_ready(gust)

    def gust_over(self, gust_number, switch_shared_us):
        super().gust_over(gust_number, switch_shared_us)
        with self.lock:
            if self.controller:
                self.fields |= self.controller.gust_notes(
                    None if switch_shared_us is None else switch_shared_us / 1000)
                self.reset_ms = self.flight.now_us() / 1000
                self.controller.reset(self.reset_ms)

    # ---------- called on the flight's own thread ----------

    def _command(self, spot, speed, now_ms):
        with self.lock:
            if self.controller is None:           # before the first gust: just the path
                return command_to_send(self.settings, spot, speed)
            return self.controller.command(spot, speed, now_ms)

    def _reading(self, role, row):
        with self.lock:
            if self.controller and role == 'follower':
                self.controller.on_reading(row, row['sender_time_shared_us'] / 1000)

    def _warned(self, warning, arrival):
        with self.lock:
            if self.controller:
                # No arrival time means a first message gets no lean. A second message about a
                # gust that did get one still counts (see control/warning_response.py).
                self.controller.on_warning(warning, arrival.time_ms if arrival.brace else None)

    def _note_controller(self, name, now_ms, detail):
        self.flight.event(name, 'computer', None, round(now_ms * 1000), detail, 'follower',
                          self.gust['gust_number'] if self.gust else None)


class UntilTimeIsUp:
    """The gust plan, but it runs out when this flight can't fit another gust."""

    def __init__(self, plan, flight, spacing):
        self.plan, self.flight, self.spacing = plan, flight, spacing
        self.why = None

    def __getattr__(self, name):
        return getattr(self.plan, name)

    def next(self):
        gust, get, unknown = self.plan.next(), self.flight.settings.get, self.flight.settings.is_unknown
        left_s = get('flight.max_flight_s') - self.flight.seconds()
        volts = min(d.reading['battery_v'] for d in self.flight.drones.values())
        if gust is None:
            self.why = 'the whole plan is done'
        elif gust['spacing'] != self.spacing:
            self.why = 'the next gust needs the other spacing'
        elif left_s < get('flight.last_gust_needs_s'):
            self.why = 'this flight has no time for another gust'
        elif not unknown('battery.min_usable_v') and volts < get('battery.min_usable_v'):
            self.why = 'the batteries are too low for another gust'
        return None if self.why else gust


def spacing_of(plan):
    gust = plan.next()
    if gust is None:
        raise SettingWrong('Every gust in this plan is done.')
    return gust['spacing']


def drone_plans(settings, roles=BOTH):
    """Where the drones go. They keep going around until the session ends."""
    spots = {'scout': scout_spot(settings), 'follower': follower_spot(settings)}
    return make_plans(settings, {role: spots[role] for role in roles})


def check_same_purpose(settings, plan):
    """A practice flight must not use up gusts of the plan for the main trials."""
    ours = '_%s_run' % LABELS[settings.get('run.purpose')]
    for tries in plan.tries.values():
        for one in tries:
            if one['run_name'] and ours not in one['run_name']:
                raise SettingWrong('This plan was already used for %s, and run.purpose is now %s. '
                                   'Make a new plan.' % (one['run_name'],
                                                         settings.get('run.purpose')))


def sensor_gap_m(settings, plan):
    """How close the edge of a drone comes to the wind sensor on one lap, if it flies perfectly.
    The sensor is on a stand, so this looks from above and leaves out the height."""
    sensor = sensor_spot(settings)
    half = math.hypot(settings.get('drone_body.width_m'), settings.get('drone_body.length_m')) / 2
    lap = plan.path.lap_seconds
    # A scout that hovers has a path too, but it never leaves the spot above its start.
    spots = [plan.path.spot(lap * (1 + n / 200), 3) for n in range(200)] if plan.moves else []
    return min(math.dist(spot[:2], sensor[:2]) for spot in [plan.above, *spots]) - half


def check_sensor_gap(settings, plans, simulated):
    """The scout flies beside the wind sensor. A real flight refuses a path that comes too close."""
    if 'scout' not in plans or settings.get('wind_sensor.kind') == 'none':
        return
    gap = sensor_gap_m(settings, plans['scout'])
    wanted = settings.get('flight_area.min_gap_to_things_m')
    if gap >= wanted:
        return
    words = ('On a perfect %s the edge of the scout comes within %.2f m of the wind sensor. It '
             'should be at least %.2f m' % (settings.get('run.path'), gap, wanted))
    if not simulated:
        raise SettingWrong(words + '. Pick another path, or ask the team where the sensor goes.')
    say('WARNING: %s, so a real flight would refuse.' % words)


def check_all(settings, plan, simulated, plans=None):
    """Every reason not to start, before a single port or radio is opened. plans: where the
    drones go, if it isn't both drones on their paths."""
    class OnlyChecking:
        used_for = 'pretend' if simulated else 'flight'
        has_drones = True
    check_before_start(settings, plan, OnlyChecking, simulated)
    check_gust_run(settings, settings.get('run.purpose') == 'calibration')
    for own in {(g['test'], g['gust_type']): settings_for(settings, g)
                for g in plan.gusts}.values():
        if not simulated:
            check_ready_to_fly(own)
    if not simulated:
        check_src_allows(settings)
        check_same_purpose(settings, plan)
    if not simulated and settings.get('run.purpose') != 'practice' and (
            settings.get('wind_sensor.kind') == 'none'):
        raise SettingWrong('There is no wind sensor (wind_sensor.kind), so none of these gusts '
                           'could count.')
    if settings.get('gust_schedule.wait_min_s') < settings.get('learning.settle_after_reset_s'):
        raise SettingWrong('The random wait is too short for the controller to settle after '
                           'its reset.')
    plans = plans or drone_plans(settings)
    problems = room_problems(settings, plans)
    if problems:
        raise SettingWrong("This path doesn't fit. " + '. '.join(problems))
    check_sensor_gap(settings, plans, simulated)


def pid_problems(settings, links):
    found = []
    for link in links.values():
        try:
            found += ['%s: %s' % (link.name, problem)
                      for problem in check_drone_pid(settings, link.read_setting)]
        except Exception as why:
            found.append('%s: could not read its controller settings (%s)' % (link.name, why))
    return found


def session(settings, rig, time, links, plan, log, gusts, keys, start, fitted, simulated,
            plans=None):
    """One flight. start(flight) must call flight.step() steadily until the flight is over.

    Returns (why it ended, boards that did not confirm the stop, runner, flight).
    Whatever goes wrong: the rig stops first, then the drones land, then the log is saved.
    In the air, the first ENTER or Ctrl+C does the same, and the second cuts the motors.
    """
    flight = Flight(settings, links, plans or drone_plans(settings), lambda: time.now_us, say,
                    lambda: keys() if flight.flying else [], log)
    drones = GustDrones(flight, fitted, 'pretend' if simulated else 'flight',
                        settings.get('run.purpose') == 'calibration')
    flight.more_checks.append(lambda: pid_problems(settings, links))
    until = UntilTimeIsUp(plan, flight, settings.get('run.spacing'))
    runner = GustRunner(settings, rig, time, drones, log, until, simulated, say=say)
    reason, missing = 'nobody typed go, or a check failed', None
    with ctrl_c_lands(flight):
        try:
            if ask_to_fly(flight, lambda seconds: time.run_for(seconds * 1e6), keys):
                flight.take_off()
                start(flight)
                say('Flying. The fans start once every drone is on its path.')
                while not flight.all_on_path():
                    if flight.stopped_early or flight.over:
                        raise StopNow('the drones had to land')
                    time.run_for(LOOK_US)
                reason, missing = runner.run(gusts)
                reason = until.why or flight.stopped_early or reason
        except StopNow as why:
            reason = flight.stopped_early or str(why)
        except KeyboardInterrupt:       # only before takeoff. In the air it lands the drones
            reason = 'someone pressed Ctrl+C'
        except Exception as why:
            reason = 'a mistake in our code: %r' % why
        finally:
            if missing is None:
                missing = rig.stop_everything()
            if flight.flying:
                if until.why or runner.good >= gusts:
                    flight.finish()
                else:
                    flight.land(reason)
            while flight.flying:
                try:
                    time.run_for(LOOK_US)
                except Exception:
                    pass                # the rig is stopped. Nothing may keep the drones up
            flight.write()
            flight.write_clocks()
    return reason, missing, runner, flight


def report(reason, missing, runner, flight):
    say('Session over: %s. %d good gusts.' % (reason, runner.good))
    if missing:
        say('DANGER: the %s did not confirm the stop. TURN THE FAN POWER SWITCH OFF NOW.'
            % ' and the '.join(missing))
    if flight.stopped_early:
        say('The drones landed early: %s' % flight.stopped_early)


# ---------- pretend ----------

class PretendWindSense:
    """Stands in for the wind app on the scout: the true pretend wind plus noise."""

    def __init__(self, settings, time, scout):
        from warning.gust_watch import GustWatch
        self.noise = settings.get('sim.wind_estimate_noise_m_s')
        self.time, self.scout, self.watch = time, scout, GustWatch(settings)
        self.next_us = 0
        time.things.append(self)

    def tick(self):
        if self.time.now_us() < self.next_us:
            return
        self.next_us = self.time.now_us() + 10_000
        scout = self.scout
        scout.wind_estimate = max(0.0, scout.wind(scout.position)[0]
                                  + self.time.random.gauss(0, self.noise))
        warning = self.watch.feel(scout.wind_estimate, scout.position, scout.clock_us() / 1000)
        if warning:
            scout.app.send_own(warning)


def pretend_links(settings, pretend, roles=BOTH):
    """Pretend drones in front of a pretend fan wall."""
    from control.pid import DRONE_NAMES
    from flight.pretend import PretendDrone, WorldTime
    from warning.pretend_app import connect_apps
    time = WorldTime(pretend.world)
    plans, links = drone_plans(settings), {}
    for app, role in zip(connect_apps(time), BOTH):
        if role not in roles:
            continue
        drone = links[role] = PretendDrone(
            time, 'Pretend ' + role, plans[role].floor_spot, app=app,
            clock_start_us=settings.get('sim.%s_clock_start_us' % role),
            clock_rate=settings.get('sim.%s_clock_rate' % role), motion=settings)
        drone.wind = lambda at: pretend.wall.wind_vector(
            flap_distance_from_x(settings, at[0]), *at[1:])
        drone.settings_on_board = {'stabilizer.controller': 1} | {
            name: settings.get('pid.' + ours) for ours, names in DRONE_NAMES.items()
            for name in names}
    if 'scout' in roles:
        PretendWindSense(settings, time, links['scout'])
    return links


def pretend_flight(settings, plan, out, gusts, fitted, label='gusts', break_it=None):
    """One pretend flight. break_it(pretend, links, plan) lets a test cause trouble."""
    from rig.pretend import PretendRig
    settings = settings.changed({'run.spacing': spacing_of(plan)})
    check_all(settings, plan, True)
    pretend = PretendRig(settings)
    links = pretend_links(settings, pretend)

    def start(flight):
        def step():
            if flight.flying:
                flight.step()
        pretend.world.every(1e6 / settings.get('flight.commands_per_s'), step)
        if break_it:
            break_it(pretend, links, flight)
    with RunLog(out, next_run_name(out, 'SIM-' + label), settings) as log:
        ended = session(settings, pretend.rig, pretend.world, links, plan, log, gusts,
                        PretendKeys(), start, fitted, True)
    return ended, log, pretend, links


def pretend_fitted(folder):
    """The learning controller's numbers, fitted to pretend flights. Kept for next time."""
    from control.pretend_gust import pretend_training, save_new
    file = os.path.join(folder, 'fitted', 'learning.json')
    if not os.path.exists(file):
        say('Making pretend training flights first. This takes about half a minute.')
        with tempfile.TemporaryDirectory() as scratch:
            save_new(file, pretend_training(scratch)[0])
    with open(file) as f:
        return json.load(f)


# ---------- real ----------

def ask(keys, time, question, word):
    say(question)
    keys()
    while True:
        lines = keys()
        if lines:
            return lines[0] is not None and lines[0].strip().lower() == word
        time.run_for(LOOK_US)


def real_flight(settings, plan, out, gusts):
    settings = settings.changed({'run.spacing': spacing_of(plan)})
    check_all(settings, plan, False)
    learning = any(settings.get('tests.%s.controller' % g['test']) == 'learning'
                   for g in plan.gusts)
    fitted = load_fitted(settings.get('learning.fitted_file')) if learning else None

    def job(rig, time, links, keys, start, log):
        return session(settings, rig, time, links, plan, log, gusts, keys, start, fitted, False)
    return with_real_hardware(settings, BOTH, out, LABELS[settings.get('run.purpose')], job,
                              report)


def with_real_hardware(settings, roles, out, label, job, report):
    """Connect to the drones, then the boards, then run job. Call every check first.

    job(rig, time, links, keys, start, log) returns what report(...) wants. Whatever happens,
    the boards get a stop and the radio stays open until the flight is over.
    """
    from flight.radio_drone import RadioDrone, address_for, start_radio
    from rig.boards import Rig
    from rig.real_ports import RealTime, connect
    from rig.run import names_needed
    keys, time = Keyboard(), RealTime()
    if hasattr(signal, 'SIGHUP'):          # a closed window should land, not drop
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    rig, links, threads = Rig(settings, time), {}, []
    try:
        # The drones first: connecting to one can take longer than the 1 second a board waits
        # for its next message.
        start_radio()
        for role in roles:
            name = settings.get('run.%s_drone' % role)
            links[role] = link = RadioDrone(name, address_for(settings, name),
                                            lambda: time.now_us)
            say('Connecting to %s...' % name)
            if not link.connect(settings.get('logging.drone_rate_hz')):
                raise StopNow('%s is not answering. Is it on?' % name)
        say('Opening the USB ports restarts the Arduino, and the fans can jump to full speed.')
        if not ask(keys, time, 'Is the FAN POWER OFF? Type off:', 'off'):
            raise StopNow('turn the fan power off first')
        connect(settings, rig, time, names_needed(settings))
        if not ask(keys, time, 'The boards are running. Safety glasses on, guards on, nobody near '
                   'the fans or flaps, and one person at the fan power switch the whole time. '
                   'Turn the FAN POWER ON, then type on:', 'on'):
            raise StopNow('nobody typed on')
        with RunLog(out, next_run_name(out, label), settings) as log:
            ended = job(rig, time, links, keys,
                        lambda flight: threads.append(run_in_background(flight)), log)
        report(*ended)
        say('Saved in %s' % log.folder)
        say('The motors are locked. Turn each drone off and on before the next flight.')
        return 0
    except (StopNow, KeyboardInterrupt) as why:
        say('STOPPED: %s' % (str(why) or 'someone pressed Ctrl+C'))
        missing = rig.stop_everything()
        if missing:
            say('DANGER: the %s did not confirm the stop. TURN THE FAN POWER SWITCH OFF NOW.'
                % ' and the '.join(missing))
        return 1
    finally:
        for thread in threads:
            thread.join()
        for link in links.values():
            link.close()
        say('Turn the FAN POWER OFF now, before anyone unplugs a USB cable.')
        for port in time.ports:
            port.close()


def main(words=None):
    parser = argparse.ArgumentParser(description='Flights with gusts. Pretend unless --real.')
    parser.add_argument('--gusts', type=int, default=6, help='how many good gusts to do')
    parser.add_argument('--kind', default='main_with_delays',
                        help='pretend only: main, main_with_delays or spacing')
    parser.add_argument('--route', choices=['computer', 'drone_to_drone'], help='pretend only')
    parser.add_argument('--path', choices=PATHS,
                        help='pretend only')
    parser.add_argument('--real', action='store_true', help='REAL fans, flaps and drones')
    parser.add_argument('--plan', help='a plan file made with rig.plan, needed with --real')
    parser.add_argument('--out', help='folder for the logs')
    args = parser.parse_args(words)
    try:
        if args.real:
            if not args.plan:
                parser.error('--real needs --plan')
            return real_flight(load(), GustPlan(args.plan), args.out or 'flight_logs', args.gusts)
        from rig.pretend import sim_settings
        say('SIMULATED. Nothing moves, and these numbers are not a result.')
        # Only in this pretend copy.
        changes = {'flight.phase_0_page_approved': True, 'wind_sensor.kind': 'rev_p'}
        for name, value in (('run.warning_route', args.route), ('run.path', args.path)):
            if value:
                changes[name] = value
        settings, out = sim_settings(changes), args.out or 'sim_runs'
        blocks = args.gusts // len(make_plan(settings, args.kind, 1)['gusts']) + 1
        plan = GustPlan.create(os.path.join(tempfile.mkdtemp(), 'plan.json'),
                               make_plan(settings, args.kind, blocks, used_for='pretend'))
        fitted, good = pretend_fitted(out), 0
        while good < args.gusts:            # a new flight each time the battery would be used up
            ended, log, _, _ = pretend_flight(settings, plan, out, args.gusts - good, fitted,
                                              args.kind.replace('_', '-'))
            report(*ended)
            say('Log written to ' + log.folder)
            if not ended[2].good:
                return 1
            good += ended[2].good
        return 0
    except (SettingUnknown, SettingWrong, NotFrozen) as why:
        say(str(why))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
