"""Reads our log folders into columns of numbers, for training and tuning.

Only recordings that are allowed for tuning get through: medium gusts (G-med),
or flights with no gust at all. The other gust types are for testing how well
things carry over, so using them here would spoil the main result.
"""

import csv
import os

import numpy as np

NUMBERS = ['sender_time_shared_us', 'vx_m_s', 'vy_m_s', 'roll_deg', 'pitch_deg', 'yaw_deg',
           'gyro_x_deg_s', 'gyro_y_deg_s', 'gyro_z_deg_s', 'acc_x_g', 'acc_y_g', 'acc_z_g',
           'motor1', 'motor2', 'motor3', 'motor4']


class NotAllowed(Exception):
    """This recording may not be used for this."""


def read_rows(folder, name):
    with open(os.path.join(folder, name + '.csv'), newline='') as f:
        return list(csv.DictReader(f))


def number(text):
    return float(text) if text not in ('', None) else float('nan')


class Recording:
    """One drone during one gust, or one whole flight without gusts."""

    def __init__(self, folder, gust, rows, wind_rows):
        self.run = os.path.basename(os.path.normpath(folder))
        self.gust_type = gust['gust_type'] if gust else 'none'
        self.flight = '%s flight %s' % (self.run, gust['flight_number'] if gust else '1')
        self.simulated = gust['simulated'] == '1' if gust else 'SIM' in self.run
        self.columns = {name: np.array([number(row[name]) for row in rows]) for name in NUMBERS}
        self.time_ms = self.columns['sender_time_shared_us'] / 1000
        self.wind = None                   # the wind sensor, at the same moments
        if wind_rows:
            when = np.array([number(r['sensor_time_shared_us']) for r in wind_rows]) / 1000
            self.wind = np.interp(self.time_ms, when, [number(r['wind_m_s']) for r in wind_rows])
        self.zero_ms = number(gust['flap_switch_shared_us']) / 1000 if gust else None
        self.command_ms = number(gust['flap_command_shared_us']) / 1000 if gust else None

    def part(self, start_ms, end_ms):
        """True for each reading between these times."""
        return (self.time_ms >= start_ms) & (self.time_ms < end_ms)

    def calm(self):
        """The readings before the flaps opened, or all of them if there was no gust."""
        return self.time_ms < (np.inf if self.command_ms is None else self.command_ms)


def load_recordings(folders, drone, allowed=('G-med', 'none')):
    """Every valid gust in these log folders, for the scout or the follower."""
    found = []
    for folder in folders:
        samples = [r for r in read_rows(folder, 'samples') if r['drone'] == drone]
        wind = read_rows(folder, 'wind')
        gusts = read_rows(folder, 'gusts') or [None]
        for gust in gusts:
            if gust and gust['gust_type'] not in allowed:
                raise NotAllowed('%s has a %s gust. Training and tuning may only use %s.'
                                 % (folder, gust['gust_type'], ' and '.join(allowed)))
            if gust and gust['valid'] != '1':
                continue               # thrown out by the discard rules
            def mine(rows):
                return rows if gust is None else [
                    r for r in rows if r['gust_number'] == gust['gust_number']]
            if mine(samples):
                found.append(Recording(folder, gust, mine(samples), mine(wind)))
    return found


def split_by_flight(recordings, counts, seed):
    """Deal whole flights into groups. Readings from one flight never get separated,

    because they look so alike that the network would be tested on what it trained on.
    """
    flights = sorted({r.flight for r in recordings})
    if len(flights) != sum(counts):
        raise SystemExit('STOPPED: this needs %d flights, but there are %d.'
                         % (sum(counts), len(flights)))
    order = [flights[i] for i in np.random.default_rng(seed).permutation(len(flights))]
    groups, start = [], 0
    for count in counts:
        chosen = set(order[start:start + count])
        groups.append([r for r in recordings if r.flight in chosen])
        start += count
    return groups
