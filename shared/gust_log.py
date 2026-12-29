"""Writes the log files for a run. Every gust gets the same columns.

One run is one folder, named like 2027-01-02_T5_run01, with:

  gusts.csv           one row per gust: what it was, when, and if it counts
  events.csv          one row per event, with the sender's time AND the arrival time
  samples.csv         one row per drone reading, 100 a second
  wind.csv            wind speed. An empty wind_m_s means the sensor gave no usable reading, not calm
  wind_raw.csv        the sensor's own numbers, to work the speed out again after a new calibration
  clocks.csv          every clock check
  settings_used.json  the exact settings of this run

Raw logs are never changed. A folder that already exists is refused.
Units: m, ms or us (microseconds), m/s, V and degrees, as each name says.
"_shared_us" means shared time, see clocks.py. An empty box means "not known".
"""

import csv
import datetime
import os
import re

GUST_COLUMNS = [
    'run_name', 'simulated', 'flight_number', 'gust_number',   # flights and gusts count from 1
    # what was tested
    'test', 'controller', 'warning', 'warning_route', 'added_delay_ms',
    'gust_type', 'gust_open_ms', 'fan_pattern', 'fan_percent',
    'path', 'spacing_m', 'random_seed', 'block_number', 'wait_s',
    # drones and batteries
    'scout_drone', 'follower_drone', 'scout_battery_id', 'follower_battery_id',
    'scout_battery_v', 'follower_battery_v',
    # the flaps. Time zero is flap_switch_shared_us
    'flap_command_shared_us', 'flap_switch_shared_us', 'flap_close_shared_us',
    'flap_opening_ms', 'hub1_rpm', 'hub2_rpm', 'hub3_rpm',
    # the first warning the follower got
    'warning_sent_shared_us', 'warning_arrived_shared_us', 'warning_released_shared_us',
    'predicted_arrival_shared_us',
    # the learning part, empty in PID tests. Off means the drone flew on plain PID from then on.
    # Moved is how far the learned numbers were from their saved start when the switch closed
    'learning_off_reason', 'learning_off_shared_us', 'learned_moved_at_gust',
    # does it count
    'valid', 'discard_reason',
]

EVENT_COLUMNS = ['gust_number', 'event', 'sender', 'receiver', 'sender_time_us',
                 'sender_time_shared_us', 'arrival_time_shared_us', 'detail']

SAMPLE_COLUMNS = [
    'gust_number', 'drone', 'sender_time_us', 'sender_time_shared_us',
    'arrival_time_shared_us',
    'x_m', 'y_m', 'z_m', 'command_x_m', 'command_y_m', 'command_z_m',
    'vx_m_s', 'vy_m_s', 'vz_m_s',
    'roll_deg', 'pitch_deg', 'yaw_deg', 'command_roll_deg', 'command_pitch_deg',
    'gyro_x_deg_s', 'gyro_y_deg_s', 'gyro_z_deg_s', 'acc_x_g', 'acc_y_g', 'acc_z_g',
    'motor1', 'motor2', 'motor3', 'motor4', 'battery_v', 'wind_estimate_m_s',
]

WIND_COLUMNS = ['gust_number', 'sensor_time_us', 'sensor_time_shared_us',
                'arrival_time_shared_us', 'x_m', 'y_m', 'z_m', 'wind_m_s']

WIND_RAW_COLUMNS = ['gust_number', 'sensor_time_us', 'out_count', 'temperature_count', 'problem']

CLOCK_COLUMNS = ['device', 'device_us', 'shared_us', 'offset_us', 'uncertainty_us',
                 'round_trips']

FILES = {'gusts': GUST_COLUMNS, 'events': EVENT_COLUMNS, 'samples': SAMPLE_COLUMNS,
         'wind': WIND_COLUMNS, 'wind_raw': WIND_RAW_COLUMNS,
         'clocks': CLOCK_COLUMNS}

# The only allowed reasons, so nobody makes one up after seeing a result.
DISCARD_REASONS = [
    # From the approved plan, section 26
    'radio_packet_lost',
    'off_spot_before_gust',
    'tilt_limit',
    'wind_before_gust',
    'tracking_lost',
    'battery_out_of_range',
    'shuffle_failed',         # the balanced random order went wrong
    # Not in the plan's list, but these gusts can't be measured
    'flap_switch_missing',    # the switch never closed, so there is no time zero
    'stopped_early',          # someone stopped it, or a safety rule landed a drone
]

RUN_NAME = re.compile(r'\d{4}-\d{2}-\d{2}_[A-Za-z0-9-]+_run\d{2,}')


def next_run_name(folder, label, date=None):
    """The next free name, such as 2027-01-02_T5_run01."""
    start = '%s_%s_run' % (date or datetime.date.today().isoformat(), label)
    number = 1
    while os.path.exists(os.path.join(folder, '%s%02d' % (start, number))):
        number += 1
    return '%s%02d' % (start, number)


class RunLog:
    def __init__(self, folder, run_name, settings):
        if not RUN_NAME.fullmatch(run_name):
            raise ValueError('name the run like 2027-01-02_T5_run01, not %r' % run_name)
        self.run_name = run_name
        self.folder = os.path.join(folder, run_name)
        os.makedirs(self.folder)   # stops here if the folder already exists
        settings.save_copy(os.path.join(self.folder, 'settings_used.json'))
        self._open, self._writers = [], {}
        for name, columns in FILES.items():
            f = open(os.path.join(self.folder, name + '.csv'), 'w', newline='')
            self._open.append(f)
            self._writers[name] = csv.DictWriter(f, columns)
            self._writers[name].writeheader()

    def write(self, name, row):
        """Add one row. Every column has to be there. Use None for 'not known'."""
        missing = [c for c in FILES[name] if c not in row]
        extra = [c for c in row if c not in FILES[name]]
        if missing or extra:
            raise ValueError('%s.csv: missing %s, not a column %s' % (name, missing, extra))
        if name == 'gusts':
            reason = row['discard_reason']
            if row['valid'] not in (0, 1) or (row['valid'] == 1) != (reason is None):
                raise ValueError('a gust is valid (1) with no reason, or not (0) with a reason')
            if reason is not None and reason not in DISCARD_REASONS:
                raise ValueError('%r is not an allowed discard reason' % reason)
        self._writers[name].writerow(row)
        if name == 'gusts':        # a crash later must not lose this gust
            self.flush()

    def flush(self):
        for f in self._open:
            f.flush()

    def close(self):
        for f in self._open:
            f.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def read(folder, name):
    """Read one log file back as a list of rows. Every value is text."""
    with open(os.path.join(folder, name + '.csv'), newline='') as f:
        return list(csv.DictReader(f))
