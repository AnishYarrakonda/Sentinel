"""The whole of Phase 0 in simulation, in the order a team does it in person.

    python -m sim.calibration_day                  everything, takes a few minutes
    python -m sim.calibration_day --quick          every step, with fewer runs and gusts

It calls the same commands a person types, then the analysis, and stops at the first one that
fails. It uses pretend fans, a pretend sensor and pretend drones. The numbers are made up and
are never a result. The order follows the field manual and the draft Phase 0 page.
"""

import argparse
import contextlib
import io
import os
import tempfile

from analysis import phase0 as answers
from analysis import run_all
from analysis.logs import find_runs, load_run
from flight import fly_path, phase0
from rig import gust_map, wind_map
from shared.settings import load

OTHER_PATTERNS = ('half_on', 'diagonals', 'top_rows', 'bottom_rows')


class StepFailed(Exception):
    """A command of the rehearsal didn't work."""


def run_command(main, *words):
    """Run one command quietly. Its last words are shown only if it fails."""
    heard = io.StringIO()
    try:
        with contextlib.redirect_stdout(heard):
            code = main([str(word) for word in words])
    except SystemExit as why:
        code = why.code
    text = heard.getvalue()
    # The two sensor programs report a stop in words, not in their exit code.
    if code or 'To go on later' in text:
        raise StepFailed('%s %s\n%s\n%s' % (main.__module__, ' '.join(map(str, words)),
                                            text[-1500:], code or ''))
    return text


def rehearse(out, quick=False, say=print):
    """Returns (folder with the raw logs, folder with the answers, the chosen (speed, path))."""
    raw, tables = os.path.join(out, 'raw'), os.path.join(out, 'answers')
    runs, laps, seed = (1, 2, 1) if quick else (3, 5, 1)
    few = {'spread': 6, 'lean': 1, 'grid': 1, 'travel': 2} if quick else {}
    settings = load()

    def gusts(what):
        return ('--gusts', few[what]) if what in few else ()

    def step(number, words):
        say('%s  %s' % (number, words))

    def shuffled(pattern, speed):
        with contextlib.redirect_stdout(io.StringIO()):
            return phase0.order(settings, speed, pattern, runs, seed)

    def still_air():
        for path in shuffled('all_on', 'low'):
            run_command(fly_path.main, '--pretend', '--phase0', 'path', '--path', path,
                        '--laps', laps, '--follower-battery', 'PRETEND-B1', '--out', raw)

    def in_wind(pattern, *speed):
        for path in shuffled(pattern, 'medium'):
            run_command(phase0.main, 'path', '--path', path, '--pattern', pattern, *speed,
                        '--laps', laps, '--out', raw)

    step('2', 'Wind check at the scout and follower spots')
    for speed in wind_map.SPEEDS:
        run_command(wind_map.main, '--points', 'check', '--speed', speed, '--out', raw)
    step('3', 'Battery test')
    run_command(phase0.main, 'battery', '--speed', 'medium', '--out', raw)
    step('1', 'Paths in still air')
    still_air()
    step('4', 'Paths in steady wind')
    for speed in wind_map.SPEEDS:
        in_wind('all_on', '--speed', speed)
    best = answers.test_wind(answers.drift(
        [run for run in map(load_run, find_runs(raw)) if answers.kind(run) == 'path'], settings))
    if best:
        chosen = '%g' % best['fan_percent'], best['path']
        say('   Test wind: fans at %s%%, on the %s' % chosen)
    else:
        chosen = '%g' % settings.get('wind_map.low_medium_high_percent')[1], 'circle'
        say('   No pretend wind passed the three limits. In real life: stop and ask the mentor. '
            'The rehearsal goes on at %s%%, on the %s' % chosen)
    percent, path = chosen
    step('5', 'Wind maps')
    for pattern in ('all_on',) + OTHER_PATTERNS:
        run_command(wind_map.main, '--points', 'grid', '--pattern', pattern, '--speed', 'medium',
                    '--out', raw)
    for points in ('low', 'heights'):
        run_command(wind_map.main, '--points', points, '--speed', 'medium', '--out', raw)
    step('6', 'Paths under the other fan patterns')
    for pattern in OTHER_PATTERNS:
        in_wind(pattern, '--percent', percent)
    step('6b', 'Lean check, then 40 repeat gusts')
    for what in ('lean', 'spread'):
        run_command(phase0.main, what, '--path', path, '--percent', percent, *gusts(what),
                    '--out', raw)
    step('7', 'Gust grid, then travel times')
    run_command(gust_map.main, '--points', 'grid', '--percent', percent, *gusts('grid'),
                '--out', raw)
    for gust in settings.get('gust_schedule.main_gusts'):
        run_command(gust_map.main, '--points', 'travel', '--gust', gust, '--percent', percent,
                    *gusts('travel'), '--out', raw)
    step('8', 'Analysis')
    said = run_command(run_all.main, 'results', raw, '--out', tables)
    say(said)
    return raw, tables, chosen


def main(words=None):
    parser = argparse.ArgumentParser(description='Rehearse all of Phase 0 in simulation.')
    parser.add_argument('--quick', action='store_true', help='fewer runs and gusts')
    parser.add_argument('--out', help='an empty folder for the logs and answers')
    args = parser.parse_args(words)
    out = args.out or tempfile.mkdtemp(prefix='calibration_day_')
    if os.path.exists(out) and os.listdir(out):
        parser.error('%s is not empty' % out)
    print('SIMULATED. Nothing moves, and these numbers are not a result.')
    try:
        rehearse(out, args.quick)
    except StepFailed as why:
        print('THIS STEP FAILED: %s' % why)
        return 1
    print('Everything is in ' + out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
