"""Writes the fitted numbers as a C file, so the drone can use them.

    python -m estimator.export_c fitted/wind-v1.json

It writes warning/drone_app/src/wind_numbers.h. Build the drone app after that.
"""

import argparse
import os

import numpy as np

from control.freeze import fingerprint
from estimator.wind import INPUTS, load_fitted
from shared.settings import load

HERE = os.path.dirname(os.path.abspath(__file__))
HEADER = os.path.join(HERE, '..', 'warning', 'drone_app', 'src', 'wind_numbers.h')


def short_fingerprint(fitted):
    """A number the drone can report, so we can check which fitted file is on it."""
    return int(fingerprint(fitted)[:8], 16)


def to_c(settings, fitted):
    get, net = settings.get, fitted['net']
    if net['curves'] != ['relu'] * (len(net['curves']) - 1) + ['none']:
        raise ValueError('the C version only knows relu layers')
    sizes = [len(net['weights'][0])] + [len(b) for b in net['biases']]
    length = round(get('estimator.history_ms') * get('estimator.rate_hz') / 1000)
    if sizes[0] != length * len(INPUTS):
        raise ValueError('the network was trained with another history length')

    def array(name, values):
        numbers = ['%.9gf' % v if '.' in '%.9g' % v or 'e' in '%.9g' % v else '%.1ff' % v
                   for v in values]
        rows = [', '.join(numbers[i:i + 8]) for i in range(0, len(numbers), 8)]
        return 'static const float %s[%d] = {\n  %s\n};' % (name, len(numbers), ',\n  '.join(rows))

    def one(name, value):
        return '#define %s %.9ef' % (name, value)

    return '\n'.join([
        '/* Written by estimator/export_c.py. Do not edit. Simulated data: %s */'
        % ('YES, never fly this' if fitted['simulated'] else 'no'),
        '#define WIND_FINGERPRINT %du' % short_fingerprint(fitted),
        '#define WIND_USE_NETWORK %d' % (get('estimator.kind') == 'network'),
        '#define WIND_HISTORY %d' % length,
        '#define WIND_AVERAGE %d' % get('estimator.average_readings'),
        '#define WIND_WIDEST %d' % max(sizes),
        '#define NET_LAYERS %d' % (len(sizes) - 1),
        one('PHYSICS_DRAG', fitted['physics']['drag']),
        one('PHYSICS_ERROR_G', fitted['physics']['error_g']),
        one('WIND_MIDDLE', fitted['wind_middle']), one('WIND_SPREAD', fitted['wind_spread']),
        one('WIND_LOWEST', fitted['lowest_wind']), one('WIND_HIGHEST', fitted['highest_wind']),
        'static const int NET_SIZES[%d] = {%s};' % (len(sizes), ', '.join(map(str, sizes))),
        array('INPUT_MIDDLE', fitted['input_middle']), array('INPUT_SPREAD', fitted['input_spread']),
        # One row for each output, which is the order the C code reads them in.
        array('NET_WEIGHTS', np.concatenate([np.array(w).T.ravel() for w in net['weights']])),
        array('NET_BIASES', np.concatenate(net['biases']))]) + '\n'


def main(words=None):
    parser = argparse.ArgumentParser(description='Write the fitted numbers as a C file.')
    parser.add_argument('file', help='the file estimator/train.py made')
    parser.add_argument('--out', default=HEADER)
    args = parser.parse_args(words)
    with open(args.out, 'w') as f:
        f.write(to_c(load(), load_fitted(args.file)))
    print('Wrote ' + args.out)


if __name__ == '__main__':
    main()
