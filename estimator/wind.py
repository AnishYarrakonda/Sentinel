"""How the scout turns its own motion into a wind speed, in m/s downwind.

Two ways to do it:

physics   Air moving past a drone pushes on it, and its accelerometer feels
          that push. Lift points straight out of the drone's top, so whatever
          the accelerometer feels sideways is the push of the air:

              push = drag number x motor speed x (wind - drone's own speed) + small error

          We measure push and speed, and training found the drag number and the
          small error. So we can solve for the wind.

network   A small neural network that looks at the last 10 readings (100 ms).

If the network's answer makes no sense, we use the physics formula instead. The
answer always says which one it came from. warning/drone_app/src/wind_math.c
has the same math in C, for the drone.
"""

import json
import math
from collections import namedtuple

import numpy as np

from estimator.small_net import SmallNet

# The order matters: the network and the C version use the same one.
INPUTS = ['roll_deg', 'pitch_deg', 'yaw_deg', 'gyro_x_deg_s', 'gyro_y_deg_s', 'gyro_z_deg_s',
          'acc_x_g', 'acc_y_g', 'acc_z_g', 'motor1', 'motor2', 'motor3', 'motor4',
          'vx_m_s', 'vy_m_s']
FULL_MOTOR = 65535

# wind_m_s is None if there is no answer. trusted is False outside the winds we trained on.
Estimate = namedtuple('Estimate', 'wind_m_s source trusted')


def sideways_push_g(roll_deg, pitch_deg, yaw_deg, acc_x_g, acc_y_g):
    """The air's push along the room's x direction, in g. Also works on whole columns.

    The accelerometer is tilted with the drone, so this turns its two sideways
    readings back into the room's directions. It assumes the push is level.
    """
    roll, pitch, yaw = (np.radians(a) for a in (roll_deg, pitch_deg, yaw_deg))
    # How much of the room's x and y each of the drone's own directions points along.
    ahead_x, ahead_y = np.cos(yaw) * np.cos(pitch), np.sin(yaw) * np.cos(pitch)
    left_x = np.cos(yaw) * np.sin(pitch) * np.sin(roll) - np.sin(yaw) * np.cos(roll)
    left_y = np.sin(yaw) * np.sin(pitch) * np.sin(roll) + np.cos(yaw) * np.cos(roll)
    return (acc_x_g * left_y - acc_y_g * ahead_y) / (ahead_x * left_y - ahead_y * left_x)


def physics_wind(physics, inputs):
    """inputs: readings in the order of INPUTS, one per row. Gives one wind per row."""
    x = dict(zip(INPUTS, np.asarray(inputs, float).T))
    push = sideways_push_g(x['roll_deg'], x['pitch_deg'], x['yaw_deg'], x['acc_x_g'], x['acc_y_g'])
    motor = (x['motor1'] + x['motor2'] + x['motor3'] + x['motor4']) / (4 * FULL_MOTOR)
    return x['vx_m_s'] + (push - physics['error_g']) / (physics['drag'] * motor)


def network_wind(fitted, histories):
    """histories: one row per answer, with 10 readings in a row, oldest first."""
    scaled = (np.asarray(histories, float) - fitted['input_middle']) / fitted['input_spread']
    out = fitted['net'].run(scaled)[..., 0]
    return out * fitted['wind_spread'] + fitted['wind_middle']


class WindEstimator:
    """Feed it every scout reading. It answers with an Estimate."""

    def __init__(self, settings, fitted):
        get = settings.get
        self.kind = get('estimator.kind')
        if self.kind not in ('physics', 'network'):
            raise ValueError('estimator.kind has to be physics or network')
        self.fitted = ready_to_use(fitted)
        self.step_ms = 1000 / get('estimator.rate_hz')
        self.length = round(get('estimator.history_ms') / self.step_ms)
        self.average = get('estimator.average_readings')
        self.last_ms = None
        self.history = []

    def update(self, row, now_ms):
        """row uses the samples.csv names. now_ms is when the drone took it."""
        values = [math.nan if row[name] is None else float(row[name]) for name in INPUTS]
        if self.last_ms is not None and not 0 < now_ms - self.last_ms < 1.5 * self.step_ms:
            self.history = []          # a reading is missing, so start collecting again
        self.last_ms = now_ms
        if not all(math.isfinite(v) for v in values) or min(values[9:13]) <= 0:
            self.history = []
            return Estimate(None, 'none', False)
        self.history = (self.history + [values])[-self.length:]
        if self.kind == 'network' and len(self.history) == self.length:
            wind = float(network_wind(self.fitted, np.ravel(self.history)))
            if self._known(wind):
                return Estimate(wind, 'network', True)
        if len(self.history) < self.average:
            return Estimate(None, 'none', False)
        wind = float(physics_wind(self.fitted['physics'], self.history[-self.average:]).mean())
        return Estimate(wind, 'physics', self._known(wind))

    def _known(self, wind):
        """Is this a wind we trained on? Written so a broken number says no."""
        return self.fitted['lowest_wind'] <= wind <= self.fitted['highest_wind']


def ready_to_use(fitted):
    """Turn the saved lists back into arrays."""
    return fitted | {'net': SmallNet.from_dict(fitted['net']),
                     'input_middle': np.array(fitted['input_middle']),
                     'input_spread': np.array(fitted['input_spread'])}


def load_fitted(file):
    if file == 'none':
        raise SystemExit('STOPPED: the wind estimate has no fitted file yet. Make one with '
                         'estimator/train.py and put its name in estimator.fitted_file.')
    with open(file) as f:
        return json.load(f)
