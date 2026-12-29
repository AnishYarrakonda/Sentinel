"""Reads the raw log folders. It only reads. Nothing here can change a raw file.

    for run in read_runs('some/folder'):
        for gust in run.gusts: ...

Units inside the analysis: seconds after time zero (the flap switch), meters,
degrees and volts. A value that isn't in the log becomes nan ("not a number").
"""

import csv
import hashlib
import json
import os

import numpy as np

from shared.gust_log import FILES, RUN_NAME
from shared.settings import Settings

SAMPLE_NUMBERS = ['x_m', 'y_m', 'z_m', 'command_x_m', 'command_y_m', 'command_z_m',
                  'roll_deg', 'pitch_deg', 'command_roll_deg', 'command_pitch_deg', 'battery_v']
WIND_NUMBERS = ['x_m', 'y_m', 'z_m', 'wind_m_s']


class LogProblem(Exception):
    """A log can't be used the way it is."""


def number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return float('nan')


def find_runs(folder):
    """Every run folder at or below this one, in name order."""
    found = [place for place, _, files in os.walk(folder)
             if RUN_NAME.fullmatch(os.path.basename(place)) and files]
    return sorted(found, key=os.path.basename)


def fingerprints(folder):
    """A code for each raw file that changes if even one letter of the file changes."""
    codes = {}
    for run in find_runs(folder):
        for name in sorted(os.listdir(run)):
            path = os.path.join(run, name)
            if os.path.isfile(path):
                with open(path, 'rb') as f:
                    code = hashlib.file_digest(f, 'sha256').hexdigest()
                codes[os.path.basename(run) + '/' + name] = code
    return codes


def _columns(path, time_column, wanted, keys):
    """Read a big file into arrays, split by the key columns (gust number, drone)."""
    with open(path, newline='') as f:
        rows = csv.reader(f)
        header = next(rows, [])
        missing = [c for c in keys + [time_column] + wanted if c not in header]
        if missing:
            raise LogProblem('%s has no column %s' % (path, ', '.join(missing)))
        at = [header.index(c) for c in [time_column] + wanted]
        key_at = [header.index(c) for c in keys]
        parts = {}
        for row in rows:
            if len(row) != len(header):
                continue      # half a line, from a program that stopped. check_logs counts these
            parts.setdefault(tuple(row[i] for i in key_at), []).append([row[i] for i in at])
    out = {}
    for key, part in parts.items():
        try:
            table = np.array(part, dtype=float)
        except ValueError:                    # there are empty boxes
            table = np.array([[number(v) for v in row] for row in part])
        table = table[np.argsort(table[:, 0], kind='stable')]
        out[key] = {'time_us': table[:, 0]} | {
            name: table[:, i + 1] for i, name in enumerate(wanted)}
    return out


class Run:
    def __init__(self, folder):
        self.folder, self.name = folder, os.path.basename(folder)
        gone = [n for n in [f + '.csv' for f in FILES] + ['settings_used.json']
                if not os.path.exists(os.path.join(folder, n))]
        if gone:
            raise LogProblem('%s is missing %s' % (self.name, ', '.join(gone)))
        with open(os.path.join(folder, 'settings_used.json')) as f:
            self.settings = Settings(json.load(f))
        with open(os.path.join(folder, 'gusts.csv'), newline='') as f:
            self.rows = list(csv.DictReader(f))
        self.samples = _columns(os.path.join(folder, 'samples.csv'), 'sender_time_shared_us',
                                SAMPLE_NUMBERS, ['gust_number', 'drone'])
        self.wind = {key[0]: value for key, value in _columns(
            os.path.join(folder, 'wind.csv'), 'sensor_time_shared_us',
            WIND_NUMBERS, ['gust_number']).items()}

    @property
    def is_phase0(self):
        return 'phase0' in self.name.lower()

    def gust_data(self, row):
        """The readings of one gust, with t in seconds after time zero."""
        zero = number(row['flap_switch_shared_us'])

        def shift(part):
            return part and part | {'t': (part['time_us'] - zero) / 1e6}
        key = row['gust_number']
        return {'follower': shift(self.samples.get((key, 'follower'))),
                'scout': shift(self.samples.get((key, 'scout'))),
                'wind': shift(self.wind.get(key))}


def read_runs(folder):
    runs = find_runs(folder)
    if not runs:
        raise LogProblem('No run folders in %s. They look like 2027-01-02_T5_run01.' % folder)
    for run in runs:
        yield Run(run)
