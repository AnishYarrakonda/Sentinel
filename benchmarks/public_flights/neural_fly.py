"""Reads Caltech's public Neural-Fly flights into the readings our estimator uses.

These are other people's flights, not ours. See README.md for the credit and the
terms of use. The files stay out of this repo.

What we change, so estimator/wind.py can run on them as it is:

- Their fan wall blows toward -x. We turn the whole room half a turn, so the
  wind blows toward +x like ours.
- They don't share an accelerometer. We work out what one would feel from how
  the logged speed changes, plus gravity. It is a stand-in, smoother or noisier
  than a real one in ways we can't check.
- The Intel drone's files have no gyro, so we work it out from the attitude.
- The other drone's gyro is logged in the room's directions. We turn it into the
  drone's own, like ours. (We checked it against the change in attitude.)
- There was no wind sensor in the files. The "true" wind is the fan setting,
  which the authors turned into m/s. Real air in front of a fan wall is rougher.
"""

import ast
import csv
import glob
import os
from collections import namedtuple

import numpy as np

from estimator.wind import FULL_MOTOR

GRAVITY = 9.81
LARGEST_MOTOR = 2000           # the largest motor command in the files
# The wind for each fan setting, from the authors' README.
WINDS = {'nowind': 0.0, '10wind': 1.3, '20wind': 2.5, '30wind': 3.7, '35wind': 4.2,
         '40wind': 4.9, '50wind': 6.1, '70wind': 8.5, '100wind': 12.1}
SWINGING = '70p20sint'         # 8.5 + 2.4 sin(t) m/s, with no word on when t starts
HALF_TURN = np.diag([-1.0, -1.0, 1.0])

# readings has one row per moment, in the order of estimator.wind.INPUTS.
# wind is one number for a steady flight, one for each moment in delivery.py, and
# None for the flights where it swings. keep, if given, marks the moments to answer,
# and level the moments when the drone isn't climbing or coming down either.
Flight = namedtuple('Flight', 'name vehicle path controller wind rate_hz readings keep level',
                    defaults=[None, None])


def readings_from(t, v, R, motors, gyro=None):
    """Our 15 values for each moment but the first, using only that moment and the one before."""
    v, R = v @ HALF_TURN, HALF_TURN @ R @ HALF_TURN
    dt = np.diff(t)[:, None]
    felt_in_room = np.diff(v, axis=0) / dt + [0, 0, GRAVITY]
    R_now = R[1:]
    felt = np.einsum('nji,nj->ni', R_now, felt_in_room) / GRAVITY
    if gyro is None:
        change = np.einsum('nji,njk->nik', R[:-1], R_now)
        gyro = np.stack([change[:, 2, 1] - change[:, 1, 2], change[:, 0, 2] - change[:, 2, 0],
                         change[:, 1, 0] - change[:, 0, 1]], axis=1) / 2 / dt
    else:
        gyro = np.einsum('nji,nj->ni', R_now, (gyro @ HALF_TURN)[1:])
    roll = np.arctan2(R_now[:, 2, 1], R_now[:, 2, 2])
    pitch = -np.arcsin(np.clip(R_now[:, 2, 0], -1, 1))
    yaw = np.arctan2(R_now[:, 1, 0], R_now[:, 0, 0])
    return np.column_stack([np.degrees(np.stack([roll, pitch, yaw], axis=1)), np.degrees(gyro),
                            felt, motors[1:] / LARGEST_MOTOR * FULL_MOTOR, v[1:, :2]])


def read_flight(file):
    vehicle, path, controller, setting = os.path.basename(file)[:-4].split('_')
    if setting != SWINGING and setting not in WINDS:
        raise SystemExit('STOPPED: %s has a fan setting we do not know.' % file)
    with open(file, newline='') as f:
        rows = list(csv.DictReader(f))
    def column(name):
        return np.array([ast.literal_eval(row[name]) for row in rows], float)
    t = column('t')
    readings = readings_from(t, column('v'), column('R'), column('pwm'),
                             column('w') if 'w' in rows[0] else None)
    return Flight(os.path.basename(file)[:-4], vehicle, path, controller, WINDS.get(setting),
                  round(1 / np.median(np.diff(t))), readings)


def load(folder):
    """Every flight in a copy of github.com/aerorobotics/neural-fly."""
    files = sorted(glob.glob(os.path.join(folder, 'data', '*', '*.csv')))
    if len(files) != 41:
        raise SystemExit('STOPPED: expected 41 flights in %s, found %d.' % (folder, len(files)))
    return [read_flight(file) for file in files]
