"""Writes pretend raw logs whose true answer we chose, to test the analysis.

MADE-UP NUMBERS. They say nothing about how the real drones will do.

sim/ makes one gust at a time with pretend physics, so nobody knows its exact
answer. Here every gust's average deviation is picked first, and the readings are
built to match. Then we can check that the analysis finds what we put in.
"""

import math
import random

import numpy as np

from analysis.results import planned_groups
from shared.gust_log import RunLog
from sim.run_gust import sim_settings

# Average deviation in cm with PID and no warning, for each gust type.
BASE_CM = {'G-fast': 1.6, 'G-slow': 3.2, 'G-asym': 2.4}
# How much of the deviation is left, compared with no warning.
WITH_EFFECT = {'learning': 0.80, 'scout': {'PID': 0.85, 'Learning': 0.80},
               'reference': {'PID': 0.75, 'Learning': 0.70},
               'scout_zero_at_ms': 450, 'reference_zero_at_ms': 800, 'near_share': 0.5}
NO_EFFECT = {'learning': 1.0, 'scout': {'PID': 1.0, 'Learning': 1.0},
             'reference': {'PID': 1.0, 'Learning': 1.0},
             'scout_zero_at_ms': 450, 'reference_zero_at_ms': 800, 'near_share': 1.0}
GUST_SPREAD, FLIGHT_SPREAD = 0.20, 0.06
START_US = 20_000_000


def true_average(group, effect=WITH_EFFECT):
    """The average deviation we put in for a group, in cm."""
    test, gust, delay, spacing = group
    number = int(test[1])
    learning = number > 3
    warning = ('none', 'scout', 'reference')[(number - 1) % 3]
    value = BASE_CM[gust] * (effect['learning'] if learning else 1)
    if warning == 'none':
        return value
    gain = 1 - effect[warning]['Learning' if learning else 'PID']
    gain *= 1 - delay / effect[warning + '_zero_at_ms']
    return value * (1 - gain * (effect['near_share'] if spacing < 1 else 1))


def error_shape(t, gust):
    """How a gust's error grows and fades over time, with an average of exactly 1."""
    t = np.round(t, 6)         # the logs store whole microseconds
    wide = {'G-fast': 0.35, 'G-slow': 0.8, 'G-asym': 0.5}[gust]
    shape = 0.35 + 0.08 * np.sin(9 * t) + 2.0 * np.exp(-((t - 1.3) / wide) ** 2)
    inside = (t >= 0) & (t <= 4)
    return shape / (np.trapezoid(shape[inside], t[inside]) / 4)


def drone_rows(who, number, zero_us, t, spot, error, volts, tilt=4.0):
    """Sample rows for one drone. error is (x, y) in meters."""
    blank = dict.fromkeys(['gyro_x_deg_s', 'gyro_y_deg_s', 'gyro_z_deg_s', 'acc_x_g', 'acc_y_g',
                           'acc_z_g', 'wind_estimate_m_s'])
    out = []
    for i, when in enumerate(t):
        us = zero_us + round(when * 1e6)
        x, y, z = (s[i] for s in spot)
        out.append(blank | {
            'gust_number': number, 'drone': who, 'sender_time_us': us, 'sender_time_shared_us': us,
            'arrival_time_shared_us': us + 9000,
            'x_m': round(x + error[0][i], 7), 'y_m': round(y + error[1][i], 7), 'z_m': z,
            'command_x_m': x, 'command_y_m': y, 'command_z_m': z,
            'vx_m_s': 0, 'vy_m_s': 0, 'vz_m_s': 0, 'roll_deg': 0, 'pitch_deg': tilt, 'yaw_deg': 0,
            'command_roll_deg': 0, 'command_pitch_deg': tilt, 'motor1': 38000, 'motor2': 38000,
            'motor3': 38000, 'motor4': 38000, 'battery_v': volts})
    return out


def line_spot(t, center, length=0.6, speed=0.3):
    """Back and forth along the wind."""
    gone = np.mod(speed * t, 2 * length)
    x = center[0] - length / 2 + np.where(gone <= length, gone, 2 * length - gone)
    return x, np.full(len(t), center[1]), np.full(len(t), center[2])


def spoil(problem, rows, gust_row, wind_rows, zero_us, who='follower'):
    """Break one gust so that exactly one discard rule should catch it."""
    def when(r):
        return (r['sender_time_shared_us'] - zero_us) / 1e6
    mine = [r for r in rows if r['drone'] == who]
    if problem == 'tilt_limit':
        for r in mine:
            if 1.2 < when(r) < 1.4:
                r['command_pitch_deg'] = 20.0
    elif problem == 'tracking_lost':
        for r in mine:
            if 2.0 < when(r) < 2.1:
                r['x_m'] = r['y_m'] = r['z_m'] = None
    elif problem == 'radio_packet_lost':
        rows[:] = [r for r in rows if not (r['drone'] == who and 2.0 < when(r) < 2.1)]
    elif problem == 'off_spot_before_gust':
        for r in mine:
            if -0.6 < when(r) < -0.4:
                r['y_m'] += 0.2
    elif problem == 'wind_before_gust':
        for r in wind_rows:
            if r['sensor_time_shared_us'] < zero_us:
                r['wind_m_s'] += 1.0
    elif problem == 'battery_out_of_range':
        gust_row['follower_battery_v'] = 3.4
    elif problem == 'stopped_early':
        for r in mine:
            if when(r) > 1.3:
                r['x_m'] += 0.35
    elif problem == 'flap_switch_missing':
        gust_row['flap_switch_shared_us'] = gust_row['flap_opening_ms'] = None


PROBLEMS = ['tilt_limit', 'tracking_lost', 'radio_packet_lost', 'off_spot_before_gust',
            'wind_before_gust', 'battery_out_of_range', 'stopped_early', 'flap_switch_missing']


def write_clocks(log, first_us, last_us):
    for device in ('arduino', 'scout', 'follower'):
        for us in (first_us - 9e6, first_us - 6e6, last_us + 5e6):
            log.write('clocks', {'device': device, 'device_us': us, 'shared_us': us, 'offset_us': 0,
                                 'uncertainty_us': 4000, 'round_trips': 10})


def write_gust(log, settings, number, flight, zero_us, group, block, t, error, problem=None,
               volts=4.0, wait=10.0, wind_too=True):
    """Write everything one gust leaves behind."""
    test, gust, delay, spacing = group
    planned = settings.group('tests')[test]
    warned = planned['warning'] != 'none'
    sent = zero_us + (400_000 if planned['warning'] == 'scout' else 5_000)
    row = {
        'run_name': log.run_name, 'simulated': 1, 'flight_number': flight, 'gust_number': number,
        'test': test, 'controller': planned['controller'], 'warning': planned['warning'],
        'warning_route': 'computer', 'added_delay_ms': delay, 'gust_type': gust,
        'gust_open_ms': settings.get('gusts.%s.open_ms' % gust), 'fan_pattern': 'all_on',
        'fan_percent': 60, 'path': 'line', 'spacing_m': spacing, 'random_seed': 1,
        'block_number': block, 'wait_s': wait, 'scout_drone': 'Drone 2', 'follower_drone': 'Drone 1',
        'scout_battery_id': 'PRETEND-A%d' % (flight % 5), 'follower_battery_id': 'PRETEND-B%d' % (flight % 5),
        'scout_battery_v': volts, 'follower_battery_v': volts,
        'flap_command_shared_us': zero_us - 80_000, 'flap_switch_shared_us': zero_us,
        'flap_close_shared_us': zero_us + 40_000, 'flap_opening_ms': 80,
        'hub1_rpm': 1800, 'hub2_rpm': 1800, 'hub3_rpm': 1800,
        'warning_sent_shared_us': sent if warned else None,
        'warning_arrived_shared_us': sent + 15_000 if warned else None,
        'warning_released_shared_us': sent + 15_000 + 1000 * delay if warned else None,
        'predicted_arrival_shared_us': zero_us + 900_000 if warned else None,
        'valid': 1, 'discard_reason': None}
    rows = []
    if error is not None:
        rows += drone_rows('follower', number, zero_us, t, line_spot(t, (spacing, 0, 1.2)), error, volts)
        still = 0.004 + 0.001 * np.sin(7 * t)
        rows += drone_rows('scout', number, zero_us, t, line_spot(t, (0, 0, 0.9)), (still, 0 * t), volts)
    wind = []
    for w in np.arange(-1.2, 4.2, 0.05) if wind_too else ():
        us = zero_us + round(w * 1e6)
        wind.append({'gust_number': number, 'sensor_time_us': us, 'sensor_time_shared_us': us,
                     'arrival_time_shared_us': us, 'x_m': 0.0, 'y_m': 0.2, 'z_m': 0.9,
                     'wind_m_s': 0.1 + (2.0 if 0.3 < w < 0.8 else 0)})
    if problem:
        spoil(problem, rows, row, wind, zero_us)
        if problem == 'flap_switch_missing':
            row |= {'valid': 0, 'discard_reason': problem}
    log.write('gusts', row)
    for r in rows:
        log.write('samples', r)
    for r in wind:
        log.write('wind', r)


def write_main(folder, per_group=20, effect=WITH_EFFECT, thrown_out=0.06, seed=1, changes=None):
    """A whole pretend experiment. Returns what we put in, one row per gust.

    Main and delayed gusts share blocks, and the spacing test has its own flights.
    Every thrown-out gust is flown again in the next block, as the plan says.
    """
    settings, dice = sim_settings(changes), random.Random(seed)
    plan = planned_groups(settings)
    truth, flight_index, day = [], 0, 1
    for spacing_test in (False, True):
        groups = [g for g, kind in plan.items() if (kind == 'spacing') == spacing_test]
        flown = []
        for block in range(1, per_group + 1):
            part = [(g, block, None) for g in groups]
            extra = [(g, block, dice.choice(PROBLEMS)) for g in groups if dice.random() < thrown_out]
            part += extra
            dice.shuffle(part)
            flown += part
        size = 14
        for start in range(0, len(flown), size):
            flight_index += 1
            shift = math.exp(dice.gauss(0, FLIGHT_SPREAD))
            name = '2027-01-%02d_SIM-%s_run%02d' % (day, 'near' if spacing_test else 'main', flight_index)
            day = day % 28 + 1
            run_settings = settings.changed({'run.spacing': 'near' if spacing_test else 'main'})
            with RunLog(folder, name, run_settings) as log:
                part = flown[start:start + size]
                for number, (group, block, problem) in enumerate(part, 1):
                    zero = START_US + number * 11_000_000
                    t = np.arange(-1.2, 4.2, 0.01)
                    noise = math.exp(dice.gauss(0, GUST_SPREAD) - GUST_SPREAD ** 2 / 2)
                    average = true_average(group, effect) * shift * noise
                    size_m = average / 100 * error_shape(t, group[1])
                    # mostly along the path, a little across it
                    write_gust(log, run_settings, number, 1, zero, group, block, t,
                               (0.96 * size_m, 0.28 * size_m), problem, round(4.1 - 0.02 * number, 3))
                    truth.append({'run_name': name, 'gust_number': number, 'group': group,
                                  'average_cm': average, 'problem': problem})
                write_clocks(log, START_US + 11_000_000, START_US + len(part) * 11_000_000)
    return truth


# ---------- Phase 0 ----------

PHASE0_TRUTH = {'speed_m_s': 2.5, 'extra_ms': 30, 'still_cm': 1.0,
                'per_percent_cm': {'line': 0.06, 'circle': 0.10, 'ellipse': 0.08, 'helix': 0.09},
                'lap_spread': {'line': 0.03, 'circle': 0.10, 'ellipse': 0.12, 'helix': 0.15},
                'battery_from_v': 3.7}


def _map_wind(pattern, x, y, z):
    share = {'all_on': 1.0, 'half_on': 0.55, 'diagonals': 0.6, 'top_rows': 0.7, 'bottom_rows': 0.4}[pattern]
    return 2.4 * share * (1 - 0.12 * (x + 0.75)) * math.exp(-(y / 0.45) ** 4)


def write_phase0(folder, seed=1):
    """Pretend Phase 0 runs with known answers (PHASE0_TRUTH)."""
    from sim.pretend_paths import spot_on_path
    base, dice, number = sim_settings(), random.Random(seed), 0
    day = '2027-01-02_SIM-Phase0_run%02d'

    def new(**changes):
        nonlocal number
        number += 1
        settings = base.changed({k.replace('__', '.'): v for k, v in changes.items()})
        return settings, RunLog(folder, day % number, settings)

    def wind_row(gust, us, x, y, z, wind):
        return {'gust_number': gust, 'sensor_time_us': us, 'sensor_time_shared_us': us,
                'arrival_time_shared_us': us, 'x_m': x, 'y_m': y, 'z_m': z, 'wind_m_s': wind}

    for pattern in base.get('fans.patterns'):                                   # wind maps
        settings, log = new(run__fan_pattern=pattern)
        with log:
            us = 0
            for x in np.arange(0, 2.01, 0.2):
                for y in (-0.4, -0.2, 0, 0.2, 0.4):
                    for _ in range(10):
                        us += 100_000
                        log.write('wind', wind_row(0, us, round(x, 2), y, 1.2, max(
                            0, _map_wind(pattern, x, y, 1.2) + dice.gauss(0, 0.05))))
            write_clocks(log, 0, us)
    for gust in ('G-fast', 'G-slow', 'G-asym', 'G-med'):                        # travel time
        settings, log = new(run__gust_type=gust)
        with log:
            count = 0
            for from_flaps in (0.75, 1.25, 1.5, 1.75, 2.25, 2.75):
                for _ in range(20):
                    count += 1
                    zero = START_US + count * 11_000_000
                    write_gust(log, settings, count, 1, zero, ('T1', gust, 0, 1.5), 1, None, None,
                               wind_too=False)
                    arrive = from_flaps / PHASE0_TRUTH['speed_m_s'] + PHASE0_TRUTH['extra_ms'] / 1000
                    arrive += dice.gauss(0, 0.01)
                    peak = 2.2 * (1 - 0.1 * from_flaps) * (1 + max(-0.08, min(0.08, dice.gauss(0, 0.025))))
                    for t in np.arange(-1.1, 2.5, 0.01):
                        rise = 1 / (1 + math.exp(-(t - arrive) / 0.01))
                        log.write('wind', wind_row(count, zero + round(t * 1e6), from_flaps - 0.75, 0, 1.2,
                                                   0.1 + dice.gauss(0, 0.005) + (peak - 0.1) * rise))
            write_clocks(log, START_US + 11e6, START_US + count * 11e6)
    winds = [('all_on', p) for p in (0, 30, 45, 60)] + [(p, 45) for p in ('half_on', 'diagonals', 'top_rows')]
    for path in ('line', 'circle', 'ellipse', 'helix'):                         # laps
        for pattern, percent in winds:
            settings, log = new(run__path=path, run__fan_pattern=pattern, run__fan_percent=percent)
            with log:
                t = np.arange(0, 48 if path == 'helix' else 14, 0.02)
                spots = np.array([spot_on_path(settings, (1.5, 0, 1.2), s) for s in t]).T
                push = PHASE0_TRUTH['per_percent_cm'][path] * percent * (1 if pattern == 'all_on' else 0.5)
                around = 2 * math.pi * math.sqrt((0.2 ** 2 + 0.1 ** 2) / 2) / 0.3
                lap = {'line': 4.0, 'circle': math.pi * 0.25 / 0.3, 'ellipse': around,
                       'helix': 6 * math.pi * 0.25 / 0.3}[path]
                steps = np.array([0, 1, -1, 0.5, -0.5, 0])[(t // lap).astype(int) % 6]
                wobble = 1 + PHASE0_TRUTH['lap_spread'][path] * steps
                error = (PHASE0_TRUTH['still_cm'] + push) / 100 * wobble
                for r in drone_rows('follower', 0, 0, t, spots, (error, 0 * t), 4.0):
                    log.write('samples', r)
                write_clocks(log, 0, 48e6)
    for hover, count in ((True, 60), (False, 40)):                      # battery, gust spread
        settings, log = new(run__gust_type='G-med')
        with log:
            for i in range(1, count + 1):
                zero, t = START_US + i * 11_000_000, np.arange(-1.2, 4.2, 0.02)
                volts = 4.15 - 0.012 * i if hover else 4.0
                average = 2.0 * math.exp(dice.gauss(0, 0.05 if hover else GUST_SPREAD))
                if hover and volts < PHASE0_TRUTH['battery_from_v']:
                    average *= 1 + 4 * (PHASE0_TRUTH['battery_from_v'] - volts)
                size_m = average / 100 * error_shape(t, 'G-asym')
                write_gust(log, settings, i, 1, zero, ('T1', 'G-med', 0, 1.5), 1, None, None, volts=volts)
                spot = (np.full(len(t), 1.5), 0 * t, np.full(len(t), 1.2)) if hover else line_spot(t, (1.5, 0, 1.2))
                for r in drone_rows('follower', i, zero, t, spot, (size_m, 0 * t), volts):
                    log.write('samples', r)
            write_clocks(log, START_US + 11e6, START_US + count * 11e6)
