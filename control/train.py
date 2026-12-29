"""Fits the learning controller's network and starting numbers to recorded flights.

    python -m control.train fitted/learning-v1.json RUN_FOLDER RUN_FOLDER ...

Use G-med flights and flights without gusts. It works in two steps:

1. The small network learns which kinds of speed go with a push on the drone. Push = how the speed really changed, minus what the lean explains.
2. The starting numbers are fitted to calm air only (before the flaps open). So
   every gust starts from "no gust", and the controller has to notice the gust.

After this, the network never changes again. During a gust only the 9 x 2
learned numbers move, and they go back to the start before the next one.
"""

import argparse
import datetime

import numpy as np

from control.learning import FEATURE_CURVES, features, world_lean
from estimator.recordings import load_recordings
from estimator.small_net import SmallNet, smooth_l1_slope
from estimator.train import save_new
from shared.settings import load

HALF_SPAN = 3        # readings each way when working out how fast the speed changes


def pushes(rec):
    """For one recording: speeds, the push the lean doesn't explain, and if it was calm."""
    c = rec.columns
    lean = np.array([world_lean(*row) for row in
                     zip(c['roll_deg'], c['pitch_deg'], c['yaw_deg'])])
    speed = np.stack([c['vx_m_s'], c['vy_m_s']], axis=1)
    wide = 2 * HALF_SPAN
    seconds = (rec.time_ms[wide:] - rec.time_ms[:-wide])[:, None] / 1000
    speeding_up = (speed[wide:] - speed[:-wide]) / seconds
    # Average the lean over the same stretch, because it can change within it.
    push_lean = 9.81 * np.tan(np.radians(lean))
    between = (push_lean[1:] + push_lean[:-1]) / 2
    sums = np.vstack([np.zeros(2), np.cumsum(between, axis=0)])
    explained = (sums[wide:] - sums[:-wide]) / wide
    middle = slice(HALF_SPAN, -HALF_SPAN)
    whole = seconds[:, 0] < 0.015 * wide        # skip stretches with missing readings
    return (speed[middle][whole], (speeding_up - explained)[whole],
            rec.calm()[middle][whole])


def train(settings, folders, rounds=30, seed=0):
    recordings = load_recordings(folders, 'follower')
    if not recordings:
        raise SystemExit('STOPPED: no usable flights.')
    speed, push, calm = (np.concatenate(part) for part in zip(*map(pushes, recordings)))
    if not (np.isfinite(speed).all() and np.isfinite(push).all()):
        raise SystemExit('STOPPED: some readings have empty boxes.')
    net = SmallNet([2, *settings.get('learning.layer_sizes'), 2], FEATURE_CURVES + ['none'], seed)
    net.train(speed, push, smooth_l1_slope, rounds, seed=seed)
    inner = SmallNet.from_dict({'curves': FEATURE_CURVES, 'weights': net.weights[:-1],
                                'biases': net.biases[:-1]})
    phi = features(inner, speed[calm])
    # Least squares, with a small pull toward zero so no number gets huge.
    small = 1e-2 * len(phi) * np.eye(phi.shape[1])
    start = np.linalg.solve(phi.T @ phi + small, phi.T @ push[calm])
    left = push[calm] - phi @ start
    return {'what': 'learning controller', 'made_on': datetime.date.today().isoformat(),
            'simulated': any(r.simulated for r in recordings),
            'flights': sorted({r.flight for r in recordings}),
            'net': inner.to_dict(), 'start': start.tolist(),
            'calm_error_m_s2': float(np.sqrt(np.mean(left ** 2)))}


def main(words=None):
    parser = argparse.ArgumentParser(description="Fit the learning controller's starting point.")
    parser.add_argument('file', help='where to save the result')
    parser.add_argument('folders', nargs='+', help='log folders: G-med, or no gust')
    args = parser.parse_args(words)
    fitted = train(load(), args.folders)
    save_new(args.file, fitted)
    print('Saved %s, from %d flights.' % (args.file, len(fitted['flights'])))
    if fitted['simulated']:
        print('SIMULATED DATA. This tests the code. It is not a result.')


if __name__ == '__main__':
    main()
