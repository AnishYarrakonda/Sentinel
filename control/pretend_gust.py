"""One pretend gust with our real controller and wind estimate code. No hardware.

    python -m control.pretend_gust --test T5 --gust G-fast

It uses the simulator in sim/ and swaps its stand-ins for the code that will fly.
The simulator's drones are too simple to say anything about real ones, so this
only tests the code. Its numbers are MADE UP and are never a result.

The first time, it makes 10 pretend training flights and saves what it fitted in
sim_runs/fitted/, which takes about half a minute.
"""

import argparse
import json
import math
import os
import tempfile

from control import train as train_control
from control.follower import FollowerController, ResetGate
from control.pid import PidCopy, push_from_lean
from estimator import train as train_wind
from estimator.train import save_new
from estimator.wind import WindEstimator
from shared.gust_log import RunLog, next_run_name
from shared.settings import check_run
from sim.pretend_drones import STEP_US, pid_stand_in, wind_stand_in
from sim.run_gust import Session, sim_settings
from warning.arrival import estimate

RESET_AT_MS = 5000       # pretend: 4 s after the last gust, plus a little


def add_pretend_sensors(drone, row):
    """Fill in the turn rates and accelerometer, which the simulator leaves empty."""
    get, dice = drone.world.settings.get, drone.world.random
    roll, pitch = math.radians(row['roll_deg']), math.radians(row['pitch_deg'])
    rub = get('sim.wind_push_per_s') / 9.81      # the simulator's air push, in g
    push_x, push_y = (rub * (air - speed) for air, speed in zip(drone.air[:2], drone.speed))
    lift = 1 + drone.push[2] / 9.81
    before = getattr(drone, 'last_lean', drone.lean)
    drone.last_lean = drone.lean
    turn = [(a - b) / (STEP_US / 1e6) for a, b in zip(drone.lean, before)]
    felt = (push_x * math.cos(pitch),
            push_x * math.sin(pitch) * math.sin(roll) + push_y * math.cos(roll), lift)
    gyro = (-turn[1], turn[0], 0.0)
    row = dict(row)
    for axis, acc, rate in zip('xyz', felt, gyro):
        row['acc_%s_g' % axis] = acc + dice.gauss(0, get('sim.acc_noise_g'))
        row['gyro_%s_deg_s' % axis] = rate + dice.gauss(0, get('sim.gyro_noise_deg_s'))
    return row


class FollowerInSim:
    """Joins our controller to the pretend follower, with the delays a radio would add."""

    def __init__(self, settings, fitted, on_event):
        self.settings = settings
        self.controller = FollowerController(settings, fitted, on_event)
        self.pid = [PidCopy(settings), PidCopy(settings)]
        self.late = []                  # readings still on their way to the computer
        self.warning = None

    def __call__(self, drone, spot, spot_speed):
        now = drone.world.now_us / 1000
        self.late.append((now, dict(drone.sample())))
        while self.late and self.late[0][0] <= now - self.settings.get('sim.control_loop_delay_ms'):
            self.controller.on_reading(self.late[0][1], self.late.pop(0)[0])
        if drone.warning is not self.warning:
            self.warning = drone.warning
            # The same rule as flight/gust_session.py: a first message that comes too late gets
            # no lean, but a second one still counts if the first came in time
            arrival = estimate(self.settings, self.warning, drone.seen[0], now)
            self.controller.on_warning(self.warning, arrival.time_ms if arrival.brace else None)
        goal = self.controller.command(spot, spot_speed, now)
        side = [push_from_lean(pid.lean_deg(goal[i], drone.seen[i], drone.speed[i]))
                for i, pid in enumerate(self.pid)]
        return side + [pid_stand_in(drone, spot, spot_speed)[2]]


class EstimatorInSim:
    """Joins our wind estimate to the pretend scout."""

    def __init__(self, settings, fitted):
        self.estimator = WindEstimator(settings, fitted)
        self.sources = set()

    def __call__(self, drone):
        # The pretend scout asks for a wind before it has written its reading down.
        row = add_pretend_sensors(drone, super(type(drone), drone).sample())
        answer = self.estimator.update(row, drone.world.now_us / 1000)
        self.sources.add(answer.source)
        return answer.wind_m_s if answer.trusted else 0.0


def fly(settings, folder, learned=None, wind=None, run_name=None):
    """Run one pretend gust and write its log. Returns (log folder, follower, estimator)."""
    settings = settings.changed({'sim.lean_strength': 0.0})    # our own warning response instead
    check_run(settings)
    name = run_name or next_run_name(folder, 'SIM-' + settings.get('run.test'))
    with RunLog(folder, name, settings) as log:
        events = []
        follower = FollowerInSim(settings, learned, lambda *event: events.append(event))
        estimator = EstimatorInSim(settings, wind) if wind else wind_stand_in
        session = Session(settings, log, follower, estimator)
        for drone in session.drones.values():
            def send(row, drone=drone, passed_on=drone.send_sample):
                passed_on(add_pretend_sensors(drone, row))
            drone.send_sample = send
        gate = ResetGate(settings)
        def reset():
            follower.controller.reset(session.world.now_us / 1000)
            gate.was_reset(session.world.now_us / 1000)
        session.world.after(RESET_AT_MS * 1000, reset)
        # The simulator picks the gust time itself, so ask the gate at the moment it starts.
        start_gust, asked = session.wall.move_flaps, []
        def move_flaps(target):
            if target == 1:
                asked.append(gate.may_start_gust(session.world.now_us / 1000))
            start_gust(target)
        session.wall.move_flaps = move_flaps
        write_log = session.write_log
        def write_log_with_events(*args):
            for event, when, detail in events:
                session.event(event, 'computer', 'follower', when * 1000, when * 1000, when * 1000,
                              detail)
            _, _, _, switch, _ = session.flaps
            session.learning_notes = follower.controller.gust_notes(
                None if switch == -1 else session.arduino_match.to_shared_us(switch) / 1000)
            write_log(*args)
        session.write_log = write_log_with_events
        session.run()
        if asked != [True]:
            raise RuntimeError('a gust started without a settled reset before it')
    return log.folder, follower, estimator


def pretend_training(folder, flights=10):
    """Make pretend G-med flights and fit both parts to them. Returns (learned, wind)."""
    # The scout hovers here. The wind sensor stands still, so a moving scout would
    # meet the gust earlier or later than the sensor and learn the wrong answer.
    runs = [fly(sim_settings({'run.gust_type': 'G-med', 'run.random_seed': 100 + i,
                              'run.scout_moves': False}), folder)[0] for i in range(flights)]
    some = max(1, flights // 6)
    settings = sim_settings({'estimator.training_flights': flights - 2 * some,
                             'estimator.checking_flights': some,
                             'estimator.final_test_flights': some})
    return train_control.train(settings, runs), train_wind.train(settings, runs)


def main(words=None):
    parser = argparse.ArgumentParser(description='One pretend gust with our controllers.')
    parser.add_argument('--test', default='T5', help='T1 to T6')
    parser.add_argument('--gust', default='G-med', help='G-med, G-fast, G-slow or G-asym')
    parser.add_argument('--path', default='line', help='line, circle, ellipse or helix')
    parser.add_argument('--delay', type=int, default=0, help='added delay in ms')
    parser.add_argument('--seed', type=int, default=1, help='random seed')
    parser.add_argument('--estimator', default='physics', help='physics or network')
    parser.add_argument('--out', default='sim_runs', help='folder for the logs')
    args = parser.parse_args(words)
    saved = [os.path.join(args.out, 'fitted', name + '.json') for name in ('learning', 'wind')]
    if not all(os.path.exists(file) for file in saved):
        with tempfile.TemporaryDirectory() as folder:
            for file, fitted in zip(saved, pretend_training(folder)):
                if not os.path.exists(file):     # a gust session only makes learning.json
                    save_new(file, fitted)
    fitted = []
    for file in saved:
        with open(file) as f:
            fitted.append(json.load(f))
    settings = sim_settings({
        'run.test': args.test, 'run.gust_type': args.gust, 'run.path': args.path,
        'run.added_delay_ms': args.delay, 'run.random_seed': args.seed,
        'estimator.kind': args.estimator})
    folder, _, _ = fly(settings, args.out, *fitted)
    print('SIMULATED DATA. Made-up numbers for testing code, not a result.')
    print('Log written to ' + folder)


if __name__ == '__main__':
    main()
