"""Runs one complete pretend gust and writes its log. No hardware is touched.

From the main folder of the repo:

    python -m sim.run_gust                                  T1 with G-med
    python -m sim.run_gust --test T5 --gust G-fast --delay 100
    python -m sim.run_gust --set sim.flaps_stuck=true       try a broken flap

The numbers it makes are MADE UP. They test code. They say nothing about how
the real drones will do, so never put them in the notebook as a result.
"""

import argparse
import json
import random

from shared.clocks import ClockMatch
from shared.coordinates import (flap_distance_from_x, flaps_x, follower_spot, scout_spot,
                                spacing_m)
from shared.gust_log import RunLog, next_run_name
from shared.settings import check_run, controller_and_warning, load
from shared.warning import (DelayQueue, GustWarning, hold_before_sending_ms, pack,
                            unpack)
from sim.pretend_boards import PretendArduino, PretendPico
from sim.pretend_drones import PretendFollower, PretendScout, pid_stand_in, wind_stand_in
from sim.wind import FanWall
from sim.world import Link, World

CLOCK_CHECK_GAP_US = 50_000    # time between the messages of one clock check


def sim_settings(changes=None):
    """The shared settings, with made-up values where the real one is unknown."""
    settings = load()
    fill = {name: value for name, value in settings.group('sim.stands_in_for').items()
            if settings.is_unknown(name)}
    return settings.changed(fill | (changes or {}))


class Session:
    """The computer's side of one pretend gust."""

    def __init__(self, settings, log, controller, estimator):
        check_run(settings)
        get = settings.get
        self.settings, self.log = settings, log
        self.controller_name, self.warning_type = controller_and_warning(settings)
        self.world = world = World(settings, get('run.random_seed'))
        self.wall = FanWall(world)
        self.lines = []             # everything the Arduino said: (arrival time, line)
        self.asked = []             # when each clock question to the Arduino went out
        self.answers = []           # (sent, device time, received) for the current check
        self.samples, self.events, self.wind_rows = [], [], []
        self.learning_notes = {}    # what our own controller says about this gust
        self.flaps = None           # the numbers in the Arduino's GUST line
        self.reference_sent = False
        self.first = {}             # times of the first warning

        # The boards, on pretend USB cables
        self.arduino_match = ClockMatch(get('arduino.clock_wraps_at_us'))
        self.arduino = PretendArduino(world, self.wall, self.from_arduino)
        self.to_arduino = Link(world, 'usb', self.arduino.receive).send
        fans = list(self.wall.percent)
        count = get('picos.count')
        self.picos = [PretendPico(world, self.wall, fans[i::count], self.from_pico)
                      for i in range(count)]
        self.to_picos = [Link(world, 'usb', pico.receive).send for pico in self.picos]
        world.every(get('picos.keep_alive_every_ms') * 1000, self.keep_alive)

        # The drones, on pretend radio
        self.follower = PretendFollower(
            world, self.wall, 'follower', follower_spot(settings), True, controller,
            queue=DelayQueue(get('run.added_delay_ms')), on_release=self.warning_released)
        self.scout = PretendScout(
            world, self.wall, 'scout', scout_spot(settings), get('run.scout_moves'),
            pid_stand_in, estimator=estimator,
            send_warning=self.scout_warns if self.warning_type == 'scout' else None)
        self.drones = {'scout': self.scout, 'follower': self.follower}
        for drone in self.drones.values():
            drone.send_sample = Link(world, 'radio', self.keep_sample).send
        self.build_warning_route()
        world.every(1_000_000 // get('logging.drone_rate_hz'), self.read_wind_sensor)

    # ---------- the way a warning travels ----------

    def build_warning_route(self):
        """Both kinds of warning end on the same last link, into the same queue.

        computer:        scout -> computer -> follower.  The reference starts at the computer.
        drone_to_drone:  scout -> follower.  The computer hands the reference to the
                         scout, which passes it on unread.
        """
        last = Link(self.world, 'radio', self.warning_arrived).send
        first = Link(self.world, 'radio', last).send
        if self.settings.get('run.warning_route') == 'computer':
            self.scout_route, self.reference_route = first, last
        else:
            self.scout_route, self.reference_route = last, first

    def scout_warns(self, data):
        self.note_warning_sent(data, 'scout')
        self.hold_then_send(self.scout_route, data)

    def note_warning_sent(self, data, sender):
        warning = unpack(data)
        clock = self.drones[sender].clock.now_us() if sender in self.drones else self.world.now_us
        self.first.setdefault('sent', warning.sent_time_ms * 1000)
        self.event('warning_sent', sender, 'follower', clock, warning.sent_time_ms * 1000,
                   None, json.dumps(warning.__dict__))

    def warning_arrived(self, data):
        now = self.world.now_us
        self.first.setdefault('arrived', now)
        sent = unpack(data).sent_time_ms * 1000
        self.event('warning_arrived', self.warning_type, 'follower', None, sent, now)
        self.follower.receive_warning(data)

    def warning_released(self, warning, arrival_ms):
        now = self.world.now_us
        if 'released' not in self.first:
            self.first['released'] = now
            self.first['predicted'] = None if arrival_ms is None else arrival_ms * 1000
        self.event('warning_released', 'follower', 'follower', self.follower.clock.now_us(),
                   self.follower.shared_ms() * 1000, now,
                   'duration %s ms' % warning.duration_ms)

    def send_reference(self, switch_us, close_us=None):
        """Only a reference test ever gets here, so only it uses the flap switch."""
        get = self.settings.get
        distance = follower_spot(self.settings)[0] - flaps_x(self.settings)
        gust = 'gusts.%s.' % get('run.gust_type')
        travel_s = get(gust + 'travel_time_%s_ms' % get('run.spacing')) / 1000
        hit_ms = self.arduino_match.to_shared_us(switch_us) / 1000
        lasted = None if close_us is None else (
            self.arduino_match.to_shared_us(close_us) / 1000 - hit_ms)
        _, y, z = follower_spot(self.settings)
        data = pack(GustWarning(1, hit_ms, self.world.now_us / 1000,
                                get(gust + 'reference_strength_m_s'),
                                distance / travel_s, flaps_x(self.settings), y, z,
                                duration_ms=lasted, is_update=self.reference_sent))
        self.reference_sent = True
        self.note_warning_sent(data, 'computer')
        self.hold_then_send(self.reference_route, data)

    def hold_then_send(self, route, data):
        """The warning with the shorter trip waits one radio hop, so both are equally fresh."""
        hold_ms = hold_before_sending_ms(self.settings, self.warning_type)
        self.world.after(hold_ms * 1000, lambda: route(data))

    # ---------- listening ----------

    def from_arduino(self, line):
        now = self.world.now_us
        self.lines.append((now, line))
        tag, *rest = line.split(',')
        if line.startswith('OK,TIME,') and self.asked:
            self.answers.append((self.asked.pop(0), int(rest[1]), now))
            return
        self.event('message', 'arduino', 'computer', None, None, now, line)
        if line.startswith('EVT,SWITCH,') and self.warning_type == 'reference':
            self.send_reference(int(rest[1]))
        elif tag == 'GUST':
            self.flaps = [int(value) for value in rest]
            _, _, _, switch, close = self.flaps
            if switch != -1 and self.warning_type == 'reference':
                self.send_reference(switch, close)

    def from_pico(self, line):
        if not line.startswith('OK,FAN'):
            self.event('message', 'pico', 'computer', None, None, self.world.now_us, line)

    def keep_sample(self, row):
        self.samples.append(row | {'arrival_time_shared_us': self.world.now_us})

    def read_wind_sensor(self):
        """The pretend wind sensor stands beside the scout spot."""
        get = self.settings.get
        x, y, z = scout_spot(self.settings)
        beside = y + get('wind.sensor_beside_scout_m')
        wind = self.wall.wind_at(flap_distance_from_x(self.settings, x), z, beside)
        noisy = max(0.0, wind + self.world.random.gauss(0, get('sim.wind_sensor_noise_m_s')))
        reading = {'gust_number': 1, 'sensor_time_us': self.arduino.clock.now_us(),
                   'x_m': x, 'y_m': beside, 'z_m': z,
                   'wind_m_s': noisy}
        self.wind_rows.append(reading | {'arrival_time_shared_us': self.world.now_us})

    def event(self, event, sender, receiver, sender_us, sender_shared_us, arrival_us, detail=None):
        self.events.append({
            'gust_number': 1, 'event': event, 'sender': sender, 'receiver': receiver,
            'sender_time_us': sender_us, 'sender_time_shared_us': sender_shared_us,
            'arrival_time_shared_us': arrival_us, 'detail': detail})

    # ---------- doing one gust ----------

    def keep_alive(self):
        """Every board stops by itself if it hears nothing for 1 second."""
        self.tell_picos('k')
        self.to_arduino('k')

    def tell_picos(self, line):
        for send in self.to_picos:
            send(line)

    def check_clocks(self):
        """Ask every device the time, a few times over."""
        self.answers = []
        drone_answers = {name: [] for name in self.drones}
        for _ in range(self.settings.get('clocks.round_trips')):
            self.asked.append(self.world.now_us)
            self.to_arduino('t')
            for name in self.drones:
                self.ask_drone(name, drone_answers[name])
            self.world.run_for(CLOCK_CHECK_GAP_US)
        checks = [('arduino', self.arduino_match, self.answers)]
        checks += [(name, self.drones[name].match, answers)
                   for name, answers in drone_answers.items()]
        for device, match, answers in checks:
            self.log.write('clocks', {'device': device} | match.add(answers)._asdict())

    def ask_drone(self, name, answers):
        sent = self.world.now_us
        back = Link(self.world, 'radio',
                    lambda time: answers.append((sent, time, self.world.now_us)))
        Link(self.world, 'radio',
             lambda _: back.send(self.drones[name].clock.now_us())).send('time?')

    def run(self):
        get, run_for = self.settings.get, self.world.run_for
        gust = 'gusts.%s.' % get('run.gust_type')
        off = get(gust + 'rows_off')
        percent = get('run.fan_percent')
        if get('run.fan_pattern') != 'all_on':
            raise SystemExit('The simulator only knows the fan pattern all_on so far.')

        # Fans on, then wait until they are steady. A board that heard 0 percent
        # never says it's steady, so the Arduino gets the speed too.
        for number, pico in enumerate(self.picos):
            for row, column in pico.fans:
                self.to_picos[number]('f R%dC%d %d' % (row, column, 0 if row in off else percent))
        self.to_arduino('f %d' % percent)
        self.check_clocks()
        status = None
        while status is None or status[5] != '1':
            self.to_arduino('s')
            run_for(200_000)
            status = next(line for _, line in reversed(self.lines)
                          if line.startswith('STATUS')).split(',')
            if self.world.now_us > 60e6:
                raise RuntimeError('the fans never got steady')

        # A second clock check shows how fast each clock runs. It happens now, not right
        # before the gust, because extra radio messages could tip off the follower.
        self.check_clocks()

        # The random wait has its own dice, so the same seed waits equally long in every test.
        wait_s = random.Random(get('run.random_seed')).uniform(
            get('gust_schedule.wait_min_s'), get('gust_schedule.wait_max_s'))
        run_for(wait_s * 1e6)
        batteries = {name: drone.battery_v for name, drone in self.drones.items()}
        self.to_arduino('g %d' % get(gust + 'open_ms'))
        run_for((get('analysis.window_s') + 1) * 1e6)
        self.check_clocks()
        self.tell_picos('x')
        self.to_arduino('x')
        run_for(100_000)
        self.write_log(wait_s, status, batteries)

    def write_log(self, wait_s, status, batteries):
        get, shared = self.settings.get, self.arduino_match.to_shared_us
        _, _, command, switch, close = self.flaps
        found = switch != -1
        self.log.write('gusts', {
            'run_name': self.log.run_name, 'simulated': 1, 'flight_number': 1,
            'gust_number': 1, 'test': get('run.test'), 'controller': self.controller_name,
            'warning': self.warning_type, 'warning_route': get('run.warning_route'),
            'added_delay_ms': get('run.added_delay_ms'), 'gust_type': get('run.gust_type'),
            'gust_open_ms': get('gusts.%s.open_ms' % get('run.gust_type')),
            'fan_pattern': get('run.fan_pattern'), 'fan_percent': get('run.fan_percent'),
            'path': get('run.path'), 'spacing_m': spacing_m(self.settings),
            'random_seed': get('run.random_seed'), 'block_number': get('run.block_number'),
            'wait_s': wait_s,
            'scout_drone': get('run.scout_drone'), 'follower_drone': get('run.follower_drone'),
            'scout_battery_id': get('run.scout_battery_id'),
            'follower_battery_id': get('run.follower_battery_id'),
            'scout_battery_v': batteries['scout'], 'follower_battery_v': batteries['follower'],
            'flap_command_shared_us': shared(command),
            'flap_switch_shared_us': shared(switch) if found else None,
            'flap_close_shared_us': shared(close),
            'flap_opening_ms': (shared(switch) - shared(command)) / 1000 if found else None,
            'hub1_rpm': status[2], 'hub2_rpm': status[3], 'hub3_rpm': status[4],
            'warning_sent_shared_us': self.first.get('sent'),
            'warning_arrived_shared_us': self.first.get('arrived'),
            'warning_released_shared_us': self.first.get('released'),
            'predicted_arrival_shared_us': self.first.get('predicted'),
            **dict.fromkeys(('learning_off_reason', 'learning_off_shared_us',
                             'learned_moved_at_gust')), **self.learning_notes,
            # The full discard rules belong in analysis/. This only catches a missing time zero.
            'valid': int(found), 'discard_reason': None if found else 'flap_switch_missing'})
        for name, when in (('flap_command', command), ('flap_switch', switch),
                           ('flap_close', close)):
            if when != -1:
                arrived = next(at for at, line in self.lines if line.startswith('GUST'))
                self.event(name, 'arduino', 'computer', when, shared(when), arrived)
        for row in self.events:
            self.log.write('events', row)
        for row in self.samples:
            time = self.drones[row['drone']].match.to_shared_us(row['sender_time_us'])
            self.log.write('samples', row | {'gust_number': 1, 'sender_time_shared_us': time})
        for row in self.wind_rows:
            self.log.write('wind', row | {'sensor_time_shared_us': shared(row['sensor_time_us'])})


def run_gust(settings, folder, run_name=None, controller=pid_stand_in, estimator=wind_stand_in):
    """Run one pretend gust. Returns the folder with its log."""
    check_run(settings)
    run_name = run_name or next_run_name(folder, 'SIM-' + settings.get('run.test'))
    with RunLog(folder, run_name, settings) as log:
        Session(settings, log, controller, estimator).run()
    return log.folder


def main(words=None):
    parser = argparse.ArgumentParser(description='Run one pretend gust. No hardware is touched.')
    parser.add_argument('--test', help='T1 to T6')
    parser.add_argument('--gust', help='G-med, G-fast, G-slow or G-asym')
    parser.add_argument('--path', help='line, circle, ellipse or helix')
    parser.add_argument('--delay', type=int, help='added delay in ms, 0 to 600 in steps of 100')
    parser.add_argument('--seed', type=int, help='random seed')
    parser.add_argument('--set', action='append', default=[], metavar='NAME=VALUE',
                        help='change any other setting, such as sim.radio_loss=0.1')
    parser.add_argument('--out', default='sim_runs', help='folder for the logs')
    args = parser.parse_args(words)

    changes = {}
    for name, value in (('test', args.test), ('gust_type', args.gust), ('path', args.path),
                        ('added_delay_ms', args.delay), ('random_seed', args.seed)):
        if value is not None:
            changes['run.' + name] = value
    for item in args.set:
        name, _, value = item.partition('=')
        try:
            changes[name] = json.loads(value)
        except ValueError:
            changes[name] = value      # plain words, such as drone_to_drone
    settings = sim_settings(changes)
    folder = run_gust(settings, args.out)
    print('SIMULATED DATA. Made-up numbers for testing code, not a result.')
    print('%s, %s, %s path, %d ms added delay' % (
        settings.get('run.test'), settings.get('run.gust_type'), settings.get('run.path'),
        settings.get('run.added_delay_ms')))
    print('Log written to ' + folder)


if __name__ == '__main__':
    main()
