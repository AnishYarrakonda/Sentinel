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
from concurrent.futures import ProcessPoolExecutor

from analysis import phase0 as answers
from analysis import run_all
from analysis.logs import find_runs, load_run
from flight import fly_path, phase0
from rig import gust_map, wind_map
from shared.settings import load

OTHER_PATTERNS = ('half_on', 'diagonals', 'top_rows', 'bottom_rows')


LANDED = 'The drone landed early'


class StepFailed(Exception):
    """A command of the rehearsal didn't work."""


def run_command(main, *words, may_land=False):
    """Run one command quietly. Its last words are shown only if it fails. may_land: a safety
    rule may land the drone early. That is an answer, not a mistake."""
    heard = io.StringIO()
    try:
        with contextlib.redirect_stdout(heard):
            code = main([str(word) for word in words])
    except SystemExit as why:
        code = why.code
    text = heard.getvalue()
    # The two sensor programs report a stop in words, not in their exit code.
    landed_early = may_land and LANDED in text
    if (code and not landed_early) or 'To go on later' in text:
        raise StepFailed('%s %s\n%s\n%s' % (main.__module__, ' '.join(map(str, words)),
                                            text[-1500:], code or ''))
    return text


def gust_words(few, what):
    return ('--gusts', few[what]) if what in few else ()


def shuffled(settings, pattern, runs, seed):
    with contextlib.redirect_stdout(io.StringIO()):
        return phase0.order(settings, 'medium', pattern, runs, seed)


def in_wind(settings, raw, pattern, speed, runs, laps, seed):
    """Returns how many flights landed early."""
    return sum(LANDED in run_command(
        phase0.main, 'path', '--path', path, '--pattern', pattern, *speed, '--laps', laps,
        '--out', raw, may_land=True) for path in shuffled(settings, pattern, runs, seed))


def sensor_maps(raw, quick):
    """Steps 2 and 5."""
    for speed in wind_map.SPEEDS:
        run_command(wind_map.main, '--points', 'check', '--speed', speed, '--out', raw)
    for points in ('low', 'heights'):
        run_command(wind_map.main, '--points', points, '--speed', 'medium', '--out', raw)
    for pattern in OTHER_PATTERNS[:1] if quick else ('all_on',) + OTHER_PATTERNS:
        run_command(wind_map.main, '--points', 'grid', '--pattern', pattern, '--speed', 'medium',
                    '--out', raw)


def first_flights(settings, raw, runs, laps, seed):
    """Steps 3, 1 (with the 5 cm steps) and 4. Returns the first speed where a drone had to land early, or None."""
    run_command(phase0.main, 'battery', '--speed', 'medium', '--out', raw)
    for path in shuffled(settings, 'all_on', runs, seed):
        run_command(fly_path.main, '--pretend', '--phase0', 'path', '--path', path,
                    '--laps', laps, '--follower-battery', 'PRETEND-B1', '--out', raw)
    run_command(fly_path.main, '--pretend', '--phase0', 'steps', '--follower-battery',
                'PRETEND-B1', '--out', raw)
    for speed in wind_map.SPEEDS:
        if in_wind(settings, raw, 'all_on', ('--speed', speed), runs, laps, seed):
            return speed         # the page: go up only if the last speed caused no stop
    return None


def other_patterns(settings, raw, percent, runs, laps, seed):
    """Step 6."""
    for pattern in OTHER_PATTERNS:
        in_wind(settings, raw, pattern, ('--percent', percent), runs, laps, seed)


def repeat_gusts(raw, percent, path, few):
    """The lean check, the 40 gusts, then the warning lean and the moving scout."""
    for what in ('lean', 'spread', 'brace', 'scout'):
        run_command(phase0.main, what, '--path', path, '--percent', percent,
                    *gust_words(few, what), '--out', raw)


def sensor_gusts(settings, raw, percent, few):
    """Step 7."""
    run_command(gust_map.main, '--points', 'grid', '--percent', percent,
                *gust_words(few, 'grid'), '--out', raw)
    for gust in settings.get('gust_schedule.main_gusts'):
        run_command(gust_map.main, '--points', 'travel', '--gust', gust, '--percent', percent,
                    *gust_words(few, 'travel'), '--out', raw)


def rehearse(out, quick=False, say=print):
    """Returns (folder with the raw logs, folder with the answers, the chosen (speed, path)).

    Steps that don't need each other run at the same time, but never two that write runs with
    the same name.
    """
    raw, tables = os.path.join(out, 'raw'), os.path.join(out, 'answers')
    os.makedirs(raw)
    runs, laps, seed = (1, 2, 1) if quick else (3, 5, 1)
    few = {'spread': 6, 'lean': 1, 'brace': 1, 'scout': 2, 'grid': 1, 'travel': 2} if quick else {}
    settings = load()
    with ProcessPoolExecutor() as pool:
        say('Steps 1 to 5: wind check, battery, still air, steady wind and wind maps')
        maps = pool.submit(sensor_maps, raw, quick)
        stopped = pool.submit(first_flights, settings, raw, runs, laps, seed).result()
        maps.result()
        if stopped:
            say('  A drone had to land early at %s speed, so no faster speed was flown' % stopped)
        done = [load_run(run) for run in find_runs(raw)]
        best, left_out = answers.test_wind(
            answers.drift([run for run in done if answers.kind(run) == 'path'], settings),
            answers.wind_maps([run for run in done if answers.kind(run) == 'map'], settings),
            settings)
        for note in left_out:
            say('  ' + note)
        if best:
            percent, path = '%g' % best['fan_percent'], best['path']
            say('  Test wind: fans at %s%%, on the %s' % (percent, path))
        else:
            percent, path = '%g' % settings.get('wind_map.low_medium_high_percent')[1], 'circle'
            say('  No pretend wind met every rule. In real life, stop here and ask the '
                'mentor. The rehearsal goes on at %s%%, on the %s' % (percent, path))
        say('Steps 6 and 7: other fan patterns, lean check, repeat gusts, gust grid, travel times')
        for job in [pool.submit(other_patterns, settings, raw, percent, runs, laps, seed),
                    pool.submit(repeat_gusts, raw, percent, path, few),
                    pool.submit(sensor_gusts, settings, raw, percent, few)]:
            job.result()
    say('Analysis')
    say(run_command(run_all.main, 'results', raw, '--out', tables))
    return raw, tables, (percent, path)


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
