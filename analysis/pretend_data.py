"""Makes pretend raw logs with a known answer, to test the analysis.

We decide the answer first (the [pretend] group in settings.toml), hide it in
logs that look like real ones, and check that the analysis digs it out again.
These are not predictions. Every log says simulated = 1 and has SIM in its name.
"""

import os
import random

import numpy as np

from analysis.logs import Condition, wanted_conditions
from shared.gust_log import (CLOCK_COLUMNS, EVENT_COLUMNS, GUST_COLUMNS, SAMPLE_COLUMNS,
                             WIND_COLUMNS, RunLog)
from sim.pretend_paths import spot_on_path

DATE = '2027-01-01'      # pretend. Every name also says SIM
FAULTS = ['radio_packet_lost', 'off_spot_before_gust', 'tilt_limit', 'wind_before_gust',
          'tracking_lost', 'battery_out_of_range', 'flap_switch_missing', 'stopped_early']


def true_average(condition, settings, effect=True):
    """The planted answer: average error in cm for one condition."""
    p = settings.group('pretend')
    value = p['average_cm'].get(condition.gust, p['average_cm']['G-asym'])
    if not effect:
        return value
    if condition.controller == 'learning':
        value *= 1 - p['learning_improves']
    near = 'near_' if condition.spacing == 'near' else ''
    improves = {'none': 0.0, 'scout': p[near + 'scout_improves'],
                'reference': p[near + 'reference_improves']}[condition.warning]
    if condition.warning != 'none':
        improves *= 1 - condition.delay_ms / p['scout_stops_helping_ms']
    return value * (1 - improves)


def plan_flights(settings, dice, per_condition):
    """Which gusts each flight does. Every flight mixes conditions, in shuffled blocks."""
    groups = wanted_conditions(settings)
    size, flights = settings.get('pretend.gusts_per_flight'), []
    # The delay sweep shares its blocks with the main tests, as Addendum 1 says.
    for block in (groups['main'] + groups['delay sweep'], groups['spacing test']):
        line = []
        for number in range(1, per_condition + 1):
            shuffled = block[:]
            dice.shuffle(shuffled)
            line += [(number, c) for c in shuffled]
        flights += [line[i:i + size] for i in range(0, len(line), size)]
    return flights


def pretend_gusts(settings, seed=1, effect=True, per_condition=None, mixed=True):
    """One row per gust with its planted average, without making raw logs. Quick."""
    get, dice = settings.get, random.Random(seed)
    per_condition = per_condition or get('gusts_needed.per_condition')
    flights = plan_flights(settings, dice, per_condition)
    if not mixed:       # the bad way: every flight does a single condition
        line = sorted(g for flight in flights for g in flight)
        line.sort(key=lambda g: g[1])
        size = get('pretend.gusts_per_flight')
        flights = [line[i:i + size] for i in range(0, len(line), size)]
    rows = []
    for number, flight in enumerate(flights, 1):
        shift = 1 + dice.gauss(0, get('pretend.flight_spread'))
        for place, (block, condition) in enumerate(flight):
            size = max(0.2, shift * (1 + dice.gauss(0, get('pretend.gust_spread'))))
            average = size * true_average(condition, settings, effect)
            rows.append({'flight': 'F%03d' % number, 'condition': condition, 'block': block,
                         'average_cm': average, 'peak_cm': 3 * average,
                         'follower_battery_id': 'PRETEND-%d' % (number % get('pretend.batteries')),
                         'follower_battery_v': get('pretend.start_v')
                         - place * get('pretend.drop_v_per_gust')})
    return rows


class PretendRun:
    """Writes one raw run folder with many gusts."""

    def __init__(self, folder, name, settings, seed):
        self.log = RunLog(folder, name, settings)
        self.settings, self.name = settings, name
        self.dice = np.random.default_rng(seed)
        self.now_s, self.gusts = 5.0, 0
        self.on_line = settings.changed({'run.path': 'line'})
        self.step = 1 / settings.get('pretend.readings_per_s')

    def row(self, file, columns, **values):
        self.log.write(file, dict.fromkeys(columns) | values)

    def check_clocks(self):
        for device in ('arduino', 'scout', 'follower'):
            shared = self.now_s * 1e6
            self.row('clocks', CLOCK_COLUMNS, device=device, device_us=shared + 5e6,
                     shared_us=shared, offset_us=5e6, uncertainty_us=900, round_trips=10)

    def event(self, number, event, sender, receiver, when_s, arrives_s=None, detail=None):
        self.row('events', EVENT_COLUMNS, gust_number=number, event=event, sender=sender,
                 receiver=receiver, sender_time_shared_us=when_s * 1e6,
                 arrival_time_shared_us=None if arrives_s is None else arrives_s * 1e6,
                 detail=detail)

    def reading(self, number, drone, when_s, spot, off, tilt, volts, motor, pitch=None,
                wind=None):
        # The sum of both numbers is what the analysis measures, plus tracking noise.
        noise = self.dice.normal(0, self.settings.get('sim.position_noise_m'), 3) / 4
        us = round(when_s * 1e6)
        at = {a + '_m': s + o + e for a, s, o, e in zip('xyz', spot, off, noise)}
        self.row('samples', SAMPLE_COLUMNS, gust_number=number, drone=drone, sender_time_us=us,
                 sender_time_shared_us=us, arrival_time_shared_us=us + 8000, battery_v=volts,
                 command_roll_deg=0.0, command_pitch_deg=tilt, roll_deg=0.0,
                 pitch_deg=tilt if pitch is None else pitch, wind_estimate_m_s=wind,
                 command_x_m=spot[0], command_y_m=spot[1], command_z_m=spot[2],
                 motor1=motor, motor2=motor, motor3=motor, motor4=motor, **at)

    def wind_reading(self, number, when_s, x, z, speed, y=0.0):
        us = round(when_s * 1e6)
        self.row('wind', WIND_COLUMNS, gust_number=number, sensor_time_us=us,
                 sensor_time_shared_us=us, arrival_time_shared_us=us + 2000, x_m=x, y_m=y, z_m=z,
                 wind_m_s=max(0.0, speed + self.dice.normal(0, 0.03)))

    def gust(self, condition, average_cm, flight=1, block=1, battery='PRETEND-1', volts=4.1,
             fault=None, drones=('scout', 'follower'), sensor_x=0.0, sensor_z=0.9, sensor_y=0.0,
             hover=False, lean=None, estimate=None):
        """One gust whose average error is average_cm. fault: one planted reason to discard.

        lean: the warning lean, in a brace recording. estimate: (how many seconds late the scout
        feels the gust, the share of the wind it feels)."""
        get = self.settings.get
        self.gusts += 1
        n, step = self.gusts, self.step
        told = self.now_s + float(self.dice.uniform(get('gust_schedule.wait_min_s'),
                                                    get('gust_schedule.wait_max_s')))
        zero = told + 0.08
        window, wobble = get('analysis.window_s'), get('pretend.wobble_cm') / 100
        distance = (get('positions.follower_from_flaps_near_m') if condition.spacing == 'near'
                    else get('positions.follower_from_flaps_main_m'))
        spot = (distance - get('positions.scout_from_flaps_m'), 0.0,
                get('positions.follower_height_m'))

        # The error grows after the gust arrives, then fades. Its average over the
        # window is exactly what was asked for.
        times = np.arange(-1.2, window + 0.4, step)
        arrives = get('pretend.flaps_to_front_s') + distance / get('pretend.front_speed_m_s')
        since = np.clip(times - arrives, 0, None)
        bump = since * np.exp(-since / 0.35)
        inside = (times >= 0) & (times <= window)
        bump /= np.trapezoid(bump[inside], times[inside]) / window
        off = wobble + bump * (average_cm / 100 - wobble)
        volts_now = volts
        if fault == 'off_spot_before_gust':
            off = np.where(times < -0.3, 0.2, off)
        if fault == 'battery_out_of_range':
            volts_now = get('battery.min_usable_v') - 0.1
        tilts = 5 + 200 * np.clip(off, 0, None) / 10
        if fault == 'tilt_limit':
            tilts = np.where(abs(times - 1.2) < 0.1, get('limits.max_tilt_deg') + 1, tilts)
        calm = get('limits.max_pre_gust_wind_m_s') + 0.3 if fault == 'wind_before_gust' else 0.1
        reaches = get('pretend.flaps_to_front_s') + (
            sensor_x + get('positions.scout_from_flaps_m')) / get('pretend.front_speed_m_s')

        def blowing(t):
            return 2.0 / (1 + np.exp(-(t - reaches) / 0.02)) if t < reaches + 0.4 else 0.0
        for drone in drones:
            center = spot if drone == 'follower' else (0, 0, get('positions.scout_height_m'))
            for t, o, tilt in zip(times, off, tilts):
                if drone == 'follower' and fault == 'radio_packet_lost' and 1.0 < t < 1.3:
                    continue
                if fault == 'stopped_early' and t > 1.5:
                    continue
                here = center if hover else spot_on_path(self.on_line, center, zero + t)
                push = (o if drone == 'follower' else wobble, 0.0, 0.0)
                self.reading(n, drone, zero + t, here, push, float(tilt), volts_now,
                             round(min(65535, 38000 * (4.2 / volts_now) ** 2)),
                             wind=estimate[1] * (calm + blowing(t - estimate[0]))
                             if estimate and drone == 'scout' else None)
        if fault == 'tracking_lost':
            self.event(n, 'tracking_lost', 'follower', 'computer', zero + 1.0)
            self.event(n, 'tracking_back', 'follower', 'computer', zero + 1.12)
        for t in times:
            self.wind_reading(n, zero + t, sensor_x, sensor_z, calm + blowing(t), sensor_y)
        warned = {}
        if condition.warning != 'none':
            sent, arrived = zero + 0.4, zero + 0.42
            self.event(n, 'warning_sent', condition.warning, 'follower', sent)
            self.event(n, 'warning_arrived', condition.warning, 'follower', sent, arrived)
            warned = {'warning_sent_shared_us': sent * 1e6,
                      'warning_arrived_shared_us': arrived * 1e6,
                      'warning_released_shared_us': arrived * 1e6 + 1000 * condition.delay_ms}
        if lean is not None:
            self.event(n, 'lean_chosen', 'computer', 'follower', told - 5,
                       detail='%g degrees, starting %g ms early' % (
                           lean, get('warning_response.start_early_ms')))
            self.event(n, 'warning_released', 'follower', 'follower', zero + 0.42)
        test = next(t for t in self.settings.names('tests')
                    if (self.settings.get('tests.%s.controller' % t),
                        self.settings.get('tests.%s.warning' % t)) == condition[:2])
        lost = fault == 'flap_switch_missing'
        # Only what the flight program itself can know is marked in the raw log.
        marked = fault if fault in ('flap_switch_missing', 'stopped_early') else None
        self.row('gusts', GUST_COLUMNS, run_name=self.name, simulated=1, flight_number=flight,
                 gust_number=n, test=test, controller=condition.controller,
                 warning=condition.warning, warning_route=get('run.warning_route'),
                 added_delay_ms=condition.delay_ms, gust_type=condition.gust,
                 gust_open_ms=get('gusts.%s.open_ms' % condition.gust),
                 fan_pattern='all_on', fan_percent=get('run.fan_percent'), path='line',
                 spacing_m=distance - get('positions.scout_from_flaps_m'), random_seed=1,
                 block_number=block, wait_s=told - self.now_s, scout_drone='Drone 2',
                 follower_drone='Drone 1', scout_battery_id=battery + '-S',
                 follower_battery_id=battery, scout_battery_v=volts_now,
                 follower_battery_v=volts_now, flap_command_shared_us=told * 1e6,
                 flap_switch_shared_us=None if lost else zero * 1e6,
                 flap_close_shared_us=1e6 * told + 1000 * get('gusts.%s.open_ms' % condition.gust),
                 flap_opening_ms=None if lost else 80, valid=int(marked is None),
                 discard_reason=marked, **warned)
        self.now_s = zero + window + 0.5

    def jump(self, step_m):
        """The spot jumps, and the commanded and the real lean follow with the planted delays."""
        get, sent = self.settings.get, self.now_s + 1.5
        self.event(None, 'step_sent', 'computer', 'follower', sent, detail='%+.3f m' % step_m)
        for t in np.arange(-1.5, 1.5, 1 / get('logging.drone_rate_hz')):
            asked, leaned = (np.sign(step_m) * 2.5 * np.clip(
                0.5 + (t - get('pretend.' + name) / 1000) / 0.02, 0, 1) * np.exp(-max(0, t) / 2)
                for name in ('step_to_command_ms', 'step_to_lean_ms'))
            self.reading(None, 'follower', sent + t, (1.5, 0, 1.2), (0, 0, 0), asked, 4.0, 38000,
                         pitch=leaned + self.dice.normal(0, 0.02))
        self.now_s = sent + 1.5

    def finish(self):
        self.check_clocks()
        self.log.close()


def write_main_logs(folder, settings, seed=1, effect=True, per_condition=None):
    """Raw logs for the main test, delay sweep and spacing test. Returns the planted rows."""
    get, dice = settings.get, random.Random(seed)
    planted = pretend_gusts(settings, seed, effect, per_condition)
    flights = {}
    for row in planted:
        flights.setdefault(row['flight'], []).append(row)
    for number, gusts in enumerate(flights.values(), 1):
        run = PretendRun(folder, '%s_SIM-main_run%02d' % (DATE, number), settings, seed + number)
        run.check_clocks()
        for row in gusts:
            shared = dict(flight=1, block=row['block'], battery=row['follower_battery_id'],
                          volts=row['follower_battery_v'])
            if dice.random() < get('pretend.thrown_out_share'):
                row['fault'] = dice.choice(FAULTS)
                run.gust(row['condition'], row['average_cm'], fault=row['fault'], **shared)
            run.gust(row['condition'], row['average_cm'], **shared)    # the one that counts
        run.finish()
    return planted


def write_phase0_logs(folder, settings, seed=1):
    """Small pretend Phase 0 runs. The planted answers are in the [pretend] settings."""
    get, count = settings.get, {}
    dice = np.random.default_rng(seed)
    height = get('positions.follower_height_m')

    def new_run(label, **run):
        count[label] = count.get(label, 0) + 1
        used = settings.changed({'run.' + k: v for k, v in run.items()})
        made = PretendRun(folder, '%s_SIM-Phase0-%s_run%02d' % (DATE, label, count[label]),
                          used, seed + 1000 + 50 * len(count) + count[label])
        made.check_clocks()
        return made

    scout_at = get('positions.scout_from_flaps_m')
    shapes = {'all_on': lambda y, z: 1.0, 'half_on': lambda y, z: 1.0 if y < 0 else 0.3,
              'diagonals': lambda y, z: 0.6 + 0.3 * np.cos(8 * y),
              'top_rows': lambda y, z: 0.7}
    for pattern, shape in shapes.items():
        run = new_run('map', fan_pattern=pattern)
        for x in np.arange(0.75, 2.76, 0.2) - scout_at:
            for y in np.arange(-0.4, 0.41, 0.2):
                for _ in range(20):
                    speed = 2.5 * shape(y, height) * (1 - 0.1 * (x + scout_at)) * (1 - y * y)
                    run.wind_reading(None, run.now_s, round(x, 2), height, speed, round(y, 2))
                    run.now_s += run.step
        if pattern == 'all_on':      # the wind check at the scout spot, which is lower
            for _ in range(20):
                run.wind_reading(None, run.now_s, 0.0, get('positions.scout_height_m'), 2.5 * 0.925)
                run.now_s += run.step
        run.finish()

    medium = Condition('pid', 'none', 0, 'G-med', 'main')
    run = new_run('travel')
    for distance in (0.75, 1.25, 1.5, 1.75, 2.25, 2.75):
        for _ in range(8):
            run.gust(medium, 4.0, drones=(), sensor_x=distance - scout_at, sensor_z=height)
    run.finish()

    drifts = {('line', 0): 1.0, ('circle', 0): 1.2, ('ellipse', 0): 1.1, ('helix', 0): 1.4,
              ('line', 60): 5.0, ('circle', 60): 5.5, ('ellipse', 60): 5.2, ('helix', 60): 6.5}
    for (path, percent), drift in drifts.items():
        for pattern in (('all_on',) if percent == 0 else shapes):
            run = new_run('path', path=path, fan_pattern=pattern, fan_percent=percent)
            start, center = run.now_s, (get('positions.follower_from_flaps_main_m') - scout_at,
                                        0.0, height)
            seconds = 50 if path == 'helix' else 22   # a helix goes up and back down
            run.event(None, 'path_start', 'follower', 'computer', start)
            for t in np.arange(0, seconds, run.step):
                lap = int(t // 4)
                off = drift * (1 + 0.08 * np.sin(5 * lap + percent)) / 100
                run.reading(None, 'follower', start + t, spot_on_path(run.settings, center, t),
                            (off if pattern == 'all_on' else 0.8 * off, 0, 0), 5.0, 4.0, 38000)
            run.event(None, 'path_end', 'follower', 'computer', start + seconds)
            run.now_s = start + seconds
            run.finish()

    run = new_run('battery')
    for volts in np.linspace(4.15, 3.4, 45):
        worse = 1 + 4 * max(0, get('pretend.battery_bend_v') - volts)
        run.gust(medium, 4 * worse * (1 + dice.normal(0, 0.08)), volts=float(volts),
                 drones=('follower',), hover=True)
    run.finish()

    run = new_run('spread')
    for _ in range(40):
        run.gust(medium, max(1, 4 * (1 + dice.normal(0, get('pretend.gust_spread')))),
                 volts=4.0, drones=('follower',), sensor_y=get('wind.sensor_beside_scout_m'))
    run.finish()

    run = new_run('steps', fan_percent=0)
    for n in range(20):
        run.jump(-0.05 if n % 2 == 0 else 0.05)
    run.finish()

    run, best = new_run('brace'), get('pretend.best_lean_deg')
    for lean in get('phase0_flight.brace_leans_deg'):
        helps = get('pretend.best_lean_improves') * (1 - ((lean - best) / best) ** 2)
        for _ in range(get('phase0_flight.brace_gusts')):
            run.gust(medium._replace(warning='reference'),
                     4 * (1 - helps) * (1 + dice.normal(0, 0.03)), volts=4.0,
                     drones=('follower',), lean=lean)
    run.finish()

    run = new_run('scout')
    for _ in range(get('phase0_flight.scout_gusts')):
        run.gust(medium, 4.0, volts=4.0, drones=('scout',), estimate=(
            get('pretend.estimate_later_ms') / 1000, 1 - get('pretend.estimate_reads_low')))
    run.finish()


def write_all(folder, settings, **how):
    os.makedirs(folder, exist_ok=True)
    write_phase0_logs(folder, settings)
    return write_main_logs(folder, settings, **how)
