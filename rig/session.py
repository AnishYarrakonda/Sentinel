"""Runs gusts one after another: fans, random wait, flaps, log.

The drones belong to flight/. This file only knows an object with these methods
(NoDrones below shows them all):

    get_ready(gust)      called again and again until it says True
    next_spot()          optional: (seconds until the follower passes the spot on its path where
                         the flaps open, seconds for one lap), or None if it hovers
    still_ready()        False as soon as a drone has to land
    send_reference(data) carry the reference warning to the follower
    gust_over(gust_number, switch_shared_us)   after the 4 s window
    log_fields()         battery, warning and learning columns, and maybe a discard_reason

WHO MAY KNOW WHEN THE FLAPS OPEN. Only the reference warning. The flight side is
never told the wait, the next gust or the moment the flaps move. It gets the
switch time in gust_over(), when the measuring window has already closed.
"""

import math
import traceback

from shared.clocks import ClockMatch
from shared.settings import SettingWrong, check_run, controller_and_warning
from shared.coordinates import spacing_m
from rig.boards import ARDUINO, StopNow, opening_ms
from rig.patterns import fan_speeds
from rig.plan import wait_s
from rig.reference import ReferenceWarning
from rig.wind_sensor import WindLog, gust_reaches, make_sensor

LOOK_US = 50_000             # how often the wait looks if the drones are still fine
AFTER_WINDOW_US = 500_000    # a little extra after the 4 s window


class NoDrones:
    """For trying the fans and flaps with nothing in the air."""
    used_for = 'rehearsal'
    has_drones = False

    def get_ready(self, gust):
        return True

    def still_ready(self):
        return True

    def send_reference(self, data):
        pass

    def gust_over(self, gust_number, switch_shared_us):
        pass

    def log_fields(self):
        return {}


def settings_for(settings, gust):
    changes = {'run.test': gust['test'], 'run.gust_type': gust['gust_type'],
               'run.added_delay_ms': gust['added_delay_ms'], 'run.spacing': gust['spacing'],
               'run.block_number': gust['block_number']}
    if 'warning_lean_deg' in gust:       # Phase 0 only: this gust has its own warning lean
        changes['warning_response.lean_deg_per_m_s'] = gust['warning_lean_deg'] / settings.get(
            'gusts.%s.reference_strength_m_s' % gust['gust_type'])
    return settings.changed(changes)


def check_before_start(settings, plan, flight, simulated):
    """Stop before anything turns on if a number is missing or the plan doesn't fit."""
    if not simulated and not settings.get('fans.full_wall_allowed'):
        raise SettingWrong('SAFETY HOLD: the full fan wall may not run until the fan power '
                           'question is settled. Only a person may lift it, in settings.toml '
                           '(fans.full_wall_allowed).')
    used_for = getattr(flight, 'used_for', 'flight')
    if plan.used_for != used_for:
        raise SettingWrong('This plan is for %s, but this session is a %s. Mixing them would '
                           'count gusts that never happened.' % (plan.used_for, used_for))
    for name in ('fans.settle_s', 'run.fan_percent'):
        settings.get(name)
    make_sensor(settings)        # stops here if there is a sensor without a calibration
    kinds = {(gust['test'], gust['gust_type'], gust['added_delay_ms'], gust['spacing']): gust
             for gust in plan.gusts}
    for gust in kinds.values():
        own = settings_for(settings, gust)
        speeds = set(fans_for(own).values())
        if len(speeds) > 1 and settings.get('fans.speed_from') == 'hubs':
            raise SettingWrong('%s needs some fans off, and the hubs give every fan the same '
                               'speed. It needs the Picos.' % gust['gust_type'])
        if getattr(flight, 'has_drones', True):
            check_run(own)


def fans_for(own):
    return fan_speeds(own, own.get('run.fan_pattern'), own.get('run.fan_percent'),
                      own.get('gusts.%s.rows_off' % own.get('run.gust_type')))


class GustRunner:
    def __init__(self, settings, rig, time, flight, log, plan, simulated, flight_number=1,
                 say=print):
        """log is one RunLog, shared with the flight side."""
        check_before_start(settings, plan, flight, simulated)
        self.settings, self.rig, self.time = settings, rig, time
        self.flight, self.log, self.plan = flight, log, plan
        self.simulated, self.flight_number, self.say = simulated, flight_number, say
        self.clock = ClockMatch(settings.get('arduino.clock_wraps_at_us'))
        self.gust_number = 0
        self.good = 0
        self.wind = WindLog(settings, self.clock, log)
        self.wind_problem = None     # what was wrong with the wind before the last gust
        rig.on_line = self.log_line

    # ---------- the session ----------

    def run(self, how_many):
        """Do this many good gusts, then stop every board. Returns (reason, unconfirmed boards).

        Whatever goes wrong, the last thing this does is stop everything.
        """
        reason = 'finished'
        try:
            self.rig.start_watching()
            for _ in range(2):          # two checks show how fast the Arduino's clock runs
                self.check_clock()
                self.time.run_for(1_100_000)
            self.start_wind_sensor()
            failed = bad_wind = 0
            while self.good < how_many:
                gust = self.plan.next()
                if gust is None:
                    reason = 'the whole plan is done'
                    break
                reason_not = self.one_gust(gust)
                self.good += reason_not is None
                # Only a rig problem ends the session. A drone a little off its spot doesn't.
                # Any other board fault never gets here: it raises StopNow right away.
                failed = failed + 1 if reason_not == 'flap_switch_missing' else 0
                if failed >= self.settings.get('gust_schedule.failed_gusts_in_a_row'):
                    raise StopNow('%d gusts in a row had no flap switch time' % failed)
                bad_wind = bad_wind + 1 if self.wind_problem else 0
                if bad_wind >= self.settings.get('gust_schedule.failed_gusts_in_a_row'):
                    raise StopNow('%d gusts in a row had no wind reading right before them (%s), so '
                                  'they would not count' % (bad_wind, self.wind_problem))
        except StopNow as why:
            reason = str(why)
        except KeyboardInterrupt:
            reason = 'someone pressed Ctrl-C'
        except Exception as why:
            traceback.print_exc()
            reason = 'a mistake in our code: %r' % why
        finally:
            missing = self.rig.stop_everything()
        return reason, missing

    def one_gust(self, gust):
        """One gust from fans to log. Returns None if it counts so far, or why not."""
        own = settings_for(self.settings, gust)
        self.gust_number += 1
        controller, warning = controller_and_warning(own)
        row = self.empty_row(own, controller, warning)
        # If the program gets killed in this gust, this line is the only sign of it.
        self.event('gust_started', 'computer', 'computer', None, self.time.now_us, None,
                   'planned number %s' % gust['planned_number'])
        self.log.flush()
        self.rig.gust_line = None
        reference, reason = None, 'stopped_early'
        try:
            self.get_steady(own)
            row['hub1_rpm'], row['hub2_rpm'], row['hub3_rpm'] = self.rig.hub_speeds()
            told = {'gust_number': self.gust_number, 'test': gust['test'],
                    'controller': controller, 'warning': warning,
                    'gust_type': gust['gust_type'], 'spacing': gust['spacing'],
                    'added_delay_ms': gust['added_delay_ms']}
            if 'warning_lean_deg' in gust:
                told['warning_lean_deg'] = gust['warning_lean_deg']
                now = self.time.now_us
                self.event('lean_chosen', 'computer', 'follower', None, now, now,
                           '%g degrees, starting %g ms early' % (
                               gust['warning_lean_deg'],
                               own.get('warning_response.start_early_ms')))
            self.wait_for_drones(told)

            wait = self.wait_for_spot(own, wait_s(own, self.plan.seed, gust['planned_number'],
                                                  self.plan.attempt(gust)))
            row['wait_s'] = wait
            self.wind.start(self.gust_number)
            self.watch_drones(wait * 1e6)

            if warning == 'reference' and getattr(self.flight, 'has_drones', True):
                reference = ReferenceWarning(own, self.gust_number, self.clock, self.time,
                                             self.flight.send_reference, self.event)
                self.rig.on_switch = reference.switch_closed
            self.do_gust(own, reference)
            reason = None if self.rig.gust_line[3] != -1 else 'flap_switch_missing'
        except BaseException:
            self.rig.stop_everything()  # stop first, write it down after
            raise
        finally:
            self.rig.on_switch = None
            self.finish_wind(own)
            reason = self.finish_row(row, reason, reference)
            self.log.write('gusts', row)
            self.plan.note(gust['planned_number'], self.log.run_name, self.gust_number, reason)
        return reason

    def start_wind_sensor(self):
        if self.wind.sensor is None:
            self.say('WARNING: no wind sensor (wind_sensor.kind in settings.toml). Nobody can '
                     'check the wind before a gust, so none of these gusts can count as data.')
            return
        self.rig.on_wind = self.wind.heard
        self.rig.tell(ARDUINO, 'w 1')

    def finish_wind(self, own):
        if self.wind.sensor is None:
            return
        line = self.rig.gust_line
        came = bool(line) and line[3] != -1 and gust_reaches(own, fans_for(own), self.wind.spot)
        problem = self.wind.finish(self.clock.to_shared_us(line[2]) if line else None, came)
        self.wind_problem = problem
        if problem:
            self.say('WARNING: gust %d has no wind reading right before it (%s), so it can not '
                     'count as data. Check the sensor.' % (self.gust_number, problem))

    # ---------- the steps of one gust ----------

    def get_steady(self, own):
        self.rig.set_fans(fans_for(own))
        limit = self.time.now_us + own.get('fans.steady_timeout_s') * 1e6
        while not self.rig.fans_steady():
            if self.time.now_us > limit:
                raise StopNow('the fans did not get steady')
            self.watch_drones(LOOK_US)

    def wait_for_drones(self, told):
        while not self.flight.get_ready(told):
            self.watch_drones(LOOK_US)

    def watch_drones(self, for_us):
        """Wait, but stop as soon as a drone has to land."""
        end = self.time.now_us + round(for_us)
        while self.time.now_us < end:
            if not self.flight.still_ready():
                raise StopNow('a drone is landing')
            self.time.run_for(min(LOOK_US, end - self.time.now_us))

    def wait_for_spot(self, own, wait):
        """The flaps always open when the follower passes the same spot of its path (TD56). Of
        all the times it passes there between 8 and 14 s, take the one closest to the random
        wait. If one lap takes so long that there is none, take the first one after 8 s."""
        ask = getattr(self.flight, 'next_spot', None)
        passing = ask() if ask else None
        if passing is None:
            return wait
        first, lap = passing
        shortest, longest = (own.get('gust_schedule.wait_%s_s' % end) for end in ('min', 'max'))
        first += lap * max(0, math.ceil((shortest - first) / lap))
        times = [first]
        while times[-1] + lap <= longest:
            times.append(times[-1] + lap)
        return min(times, key=lambda time: abs(time - wait))

    def do_gust(self, own, reference):
        get = own.get
        open_ms = get('gusts.%s.open_ms' % get('run.gust_type'))
        started = self.time.now_us
        self.rig.start_gust(open_ms)
        # The window starts at the switch, at most the switch timeout after the command.
        longest_ms = open_ms + get('arduino.switch_timeout_ms') + get('arduino.stop_if_quiet_ms')
        told_length = False
        window_us = get('analysis.window_s') * 1e6 + get('arduino.switch_timeout_ms') * 1000
        while self.time.now_us < started + window_us + AFTER_WINDOW_US:
            self.watch_drones(10_000)
            line = self.rig.gust_line
            if line is None:
                if self.time.now_us - started > longest_ms * 1000:
                    raise StopNow('the arduino never finished the gust')
            elif reference and line[3] != -1 and not told_length:
                told_length = True
                reference.gust_over(line[3], line[4])
        self.check_clock()

    # ---------- writing it down ----------

    def check_clock(self):
        self.log.write('clocks', self.rig.ask_time(self.clock))

    def event(self, event, sender, receiver, sender_us, sender_shared_us, arrival_us, detail=None):
        self.log.write('events', {
            'gust_number': self.gust_number, 'event': event, 'sender': sender,
            'receiver': receiver, 'sender_time_us': sender_us,
            'sender_time_shared_us': sender_shared_us, 'arrival_time_shared_us': arrival_us,
            'detail': detail})

    def log_line(self, board, line):
        """Keep what the boards say, except the four hellos a second."""
        if not line.startswith(('STATUS', 'OK,TIME', 'OK,FAN')):
            self.event('message', board, 'computer', None, None, self.time.now_us, line)

    def empty_row(self, own, controller, warning):
        get = own.get
        batteries = {name: None if own.is_unknown('run.' + name) else get('run.' + name)
                     for name in ('scout_battery_id', 'follower_battery_id')}
        nothing = dict.fromkeys((
            'wait_s', 'scout_battery_v', 'follower_battery_v', 'flap_command_shared_us',
            'flap_switch_shared_us', 'flap_close_shared_us', 'flap_opening_ms', 'hub1_rpm',
            'hub2_rpm', 'hub3_rpm', 'warning_sent_shared_us', 'warning_arrived_shared_us',
            'warning_released_shared_us', 'predicted_arrival_shared_us',
            'learning_off_reason', 'learning_off_shared_us', 'learned_moved_at_gust'))
        return nothing | batteries | {
            'run_name': self.log.run_name, 'simulated': int(self.simulated),
            'flight_number': self.flight_number, 'gust_number': self.gust_number,
            'test': get('run.test'), 'controller': controller, 'warning': warning,
            'warning_route': get('run.warning_route'),
            'added_delay_ms': get('run.added_delay_ms'), 'gust_type': get('run.gust_type'),
            'gust_open_ms': get('gusts.%s.open_ms' % get('run.gust_type')),
            'fan_pattern': get('run.fan_pattern'), 'fan_percent': get('run.fan_percent'),
            'path': get('run.path'), 'spacing_m': spacing_m(own),
            'random_seed': self.plan.seed, 'block_number': get('run.block_number'),
            'scout_drone': get('run.scout_drone'), 'follower_drone': get('run.follower_drone')}

    def finish_row(self, row, reason, reference):
        """Fill in the flap times and what the flight side knows. Returns the final reason."""
        line, switch_us = self.rig.gust_line, None
        if line:
            _, _, opened, switch, closed = line
            shared = self.clock.to_shared_us
            row['flap_command_shared_us'] = shared(opened)
            row['flap_close_shared_us'] = shared(closed)
            row['flap_opening_ms'] = opening_ms(self.settings, line)
            if switch == -1:
                reason = 'flap_switch_missing'
            else:
                row['flap_switch_shared_us'] = switch_us = shared(switch)
                if row['flap_opening_ms'] > self.settings.get('limits.max_flap_opening_ms'):
                    self.say('WARNING: the flaps took %.0f ms to open. The plan allows %d.' % (
                        row['flap_opening_ms'], self.settings.get('limits.max_flap_opening_ms')))
            for name, when in (('flap_command', opened), ('flap_switch', switch),
                               ('flap_close', closed)):
                if when != -1:
                    self.event(name, 'arduino', 'computer', when, shared(when), None)
        self.flight.gust_over(self.gust_number, switch_us)
        from_flight = dict(self.flight.log_fields())
        flight_reason = from_flight.pop('discard_reason', None)
        reason = reason or flight_reason
        if reference:
            row['warning_sent_shared_us'] = reference.first_sent_us
            from_flight.pop('warning_sent_shared_us', None)
        for name, value in from_flight.items():
            if row.get(name) is not None and name not in ('scout_battery_id',
                                                          'follower_battery_id'):
                raise ValueError('the flight side may not change %s' % name)
            row[name] = value
        row['valid'], row['discard_reason'] = int(reason is None), reason
        return reason
