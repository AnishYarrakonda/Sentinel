"""The commands. From the main folder of the repo:

    python -m analysis.run check  RAW      after every session: are the logs okay?
    python -m analysis.run phase0 RAW      wind maps, travel time, drift, battery
    python -m analysis.run main   RAW      the results, once every group is full
    python -m analysis.run demo            all three, on pretend data

RAW is a folder with run folders in it. Results go in analysis_out/, and raw logs
are only read. Nothing here can reach a drone, a fan or a radio.
"""

import argparse
import os
import shutil
import subprocess
import sys

import numpy as np

from analysis import charts, check_logs, phase0
from analysis.gust_table import build, write_csv
from analysis.load_logs import LogProblem
from analysis.results import Results, planned_groups
from shared.settings import SettingUnknown, SettingWrong

SIMULATED = 'SIMULATED DATA'
EARLY = 'EARLY LOOK, NOT FINAL'


def code_version():
    """Which version of the code made the results, so nobody can swap methods quietly."""
    here = os.path.dirname(os.path.abspath(__file__))

    def git(*words):
        return subprocess.run(['git', '-C', here] + list(words), capture_output=True,
                              text=True, check=True).stdout.strip()
    try:
        changed = git('status', '--porcelain', '--', here, os.path.join(here, '..', 'shared'))
        return git('rev-parse', '--short', 'HEAD') + (' WITH UNSAVED CHANGES' if changed else '')
    except (OSError, subprocess.CalledProcessError):
        return 'unknown'


def text_table(rows, columns):
    from analysis.gust_table import show
    lines = ['| ' + ' | '.join(columns.values()) + ' |', '|' + '---|' * len(columns)]
    for r in rows:
        lines.append('| ' + ' | '.join(
            ('%.2f' % r[c] if isinstance(r[c], float) and np.isfinite(r[c]) and abs(r[c]) < 1000
             else str(show(r[c]))) for c in columns) + ' |')
    return '\n'.join(lines) + '\n'


def crossing_words(results):
    c, get = results.crossing, results.settings.get
    if not c:
        return 'Not enough delay groups yet.\n'
    g = c['gusts']
    out = ['Benefit changes by %.2f cm for every 100 ms of delay (%.2f to %.2f). [proposed]' % (
        c['slope'], *g['slope'])]
    if not c['starts_positive']:
        out.append('**There was no benefit at 0 ms, so a crossing means little.**')
    if np.isfinite(c['crossing']):
        out.append('The benefit first crosses zero at %.0f ms (%.0f to %.0f). %.0f%% of the redraws '
                   'had no crossing. [approved]' % (c['crossing'], *g['crossing'],
                                                    100 * g['no_crossing_share']))
        if results.settings.is_unknown('analysis.predicted_crossing_ms'):
            out.append('No prediction was frozen, so there is nothing to compare it with.')
        else:
            guess, near = get('analysis.predicted_crossing_ms'), get('analysis.crossing_within_ms')
            out.append('The frozen prediction was %d ms, so it is %s ±%d ms. [approved]' % (
                guess, 'within' if abs(c['crossing'] - guess) <= near else 'NOT within', near))
    else:
        out.append('No crossing within the tested range (%.0f%% of the redraws agree). [approved]'
                   % (100 * g['no_crossing_share']))
    if not c['crossing'] < 600:
        out.append('So whether a 600 ms warning does harm is **not testable**, by the plan\'s own rule.')
    if np.isfinite(c['line_crossing']):
        out.append('One straight line through all delays crosses at %.0f ms (%.0f to %.0f). [proposed]'
                   % (c['line_crossing'], *g['line_crossing']))
    return '\n'.join('- ' + line for line in out) + '\n'


def write_report(path, results, rows, stamp, short):
    columns = {'question': 'Question', 'answer': 'Answer', 'low': 'Low', 'high': 'High',
               'unit': 'Unit', 'as_expected': 'As expected?', 'note': 'Note'}

    def pick(measure, how, status=None):
        return [r for r in results.answers if r['measure'] == measure and r['redrawn_by'] == how
                and (status is None or r['status'] == status)]
    flights = len({r['flight'] for r in results.rows if r['valid']})
    parts = ['# Results\n']
    if stamp:
        parts.append('**%s.**\n' % stamp)
    parts.append('Code version: %s. %d gusts tried, %d valid, %d flights.\n' % (
        code_version(), len(results.rows), sum(r['valid'] for r in results.rows), flights))
    if short:
        parts.append('%d groups have fewer valid gusts than planned.\n' % len(short))
    if flights < results.settings.get('analysis.min_flights'):
        parts.append('**Only %d flights. Error bars by flight are too narrow with so few.**\n' % flights)
    parts += [
        '"Not shown" means the data can\'t tell. It does not mean there is no effect.\n',
        '## Main result (approved plan)\n',
        'Average path deviation from 0 to 4 s, equal weight for each gust type, 95% intervals from '
        'redrawing whole gusts.\n', text_table(pick('average deviation', 'gusts', 'approved'), columns),
        '## Benefit against delay\n', crossing_words(results),
        '## Beside it: redrawing whole flights (proposed)\n',
        'Gusts in one flight share a battery and a drift. If these intervals are clearly wider than '
        'the ones above, trust these.\n', text_table(pick('average deviation', 'flights'), columns),
        '## Beside it: peak deviation (proposed)\n', text_table(pick('peak deviation', 'gusts'), columns),
        '## Beside it: hard gusts kept (proposed)\n',
        'The plan throws out gusts that hit the tilt limit or a safety stop. Those are often the '
        'worst gusts, so here they stay in. After a stop, the error counts as the stop limit.\n',
        text_table(pick('average deviation, stops and tilt-limit gusts kept', 'gusts'), columns),
        '## Asking several questions at once\n',
        'Each extra question is another chance of a false alarm. Holm\'s correction makes up for it. '
        'The plan uses it on the secondary questions. Using it on the three main ones is proposed.\n',
        text_table([r for r in pick('average deviation', 'gusts') if r['p'] is not None],
                   {'question': 'Question', 'p': 'p', 'p_after_holm': 'p after Holm',
                    'holm_status': 'Status'}),
        '## Stops and thrown-out gusts\n',
        text_table(results.outcome_table(), {
            'group': 'Group', 'tried': 'Tried', 'valid': 'Valid', 'thrown_out_percent': 'Thrown out %',
            'stop_or_tilt_limit_percent': 'Stop or tilt limit %', 'low': 'Low', 'high': 'High',
            'refly_whole_group': 'Refly group'}),
        '## Battery (plan, section 24)\n',
        'Change in average deviation for each 0.1 V, inside the same group.\n',
        text_table(results.battery_table(), {'gusts': 'Gusts', 'cm_per_0.1_V': 'cm per 0.1 V',
                                             'low': 'Low', 'high': 'High'})]
    with open(path, 'w') as f:
        f.write('\n'.join(parts))


def run_check(raw, out):
    found, counts, discards = check_logs.check(raw, out)
    check_logs.print_check(found, counts, discards)
    return found


def run_main(raw, out, early=False):
    rows, curves, settings = build(raw)
    simulated = rows[0]['simulated'] == '1'
    results = Results(rows, settings)
    target = settings.get('gusts_needed.per_condition')
    short = [g for g in planned_groups(settings) if len(results.groups.values.get(g, ())) < target]
    if settings.is_unknown('analysis.delay_sweep_gust'):
        short.append('the delay sweep and spacing test')
    if short and not simulated and not early:
        raise LogProblem(
            '%d groups still have fewer than %d valid gusts. Looking at results early and then '
            'deciding what to do next can fool us, so this stops here. Use "check" to see the '
            'counts. If the team agreed to look early, add --early.' % (len(short), target))
    stamp = SIMULATED if simulated else EARLY if short else None
    os.makedirs(out, exist_ok=True)
    write_csv(os.path.join(out, 'gust_table.csv'), rows)
    write_csv(os.path.join(out, 'answers.csv'), results.answers)
    write_csv(os.path.join(out, 'groups.csv'), results.group_table())
    write_csv(os.path.join(out, 'stops_and_discards.csv'), results.outcome_table())
    write_csv(os.path.join(out, 'benefit_by_delay.csv'), results.delays)
    write_csv(os.path.join(out, 'battery.csv'), results.battery_table())
    write_csv(os.path.join(out, 'smallest_effect.csv'), results.power_table())
    write_report(os.path.join(out, 'results.md'), results, rows, stamp, short)
    drawer = charts.Charts(os.path.join(out, 'charts'), stamp)
    charts.draw_main(drawer, results, rows, curves)
    print('%sResults in %s (start with results.md)' % (stamp + '. ' if stamp else '', out))
    return results


def run_phase0(raw, out):
    result = phase0.analyze(raw, out)
    stamp = SIMULATED if result['simulated'] else None
    drawer = charts.Charts(os.path.join(out, 'charts'), stamp)
    charts.draw_phase0(drawer, result)
    print('%sPhase 0 results in %s' % (stamp + '. ' if stamp else '', out))
    for name, value in result['suggest'].items():
        print('  suggested %s = %s (a person decides)' % (
            name, '%.3f' % value if isinstance(value, float) else value))
    return result


def run_demo(out, per_group):
    from analysis.pretend_data import write_main, write_phase0
    if os.path.isdir(out):
        if not os.path.exists(os.path.join(out, 'PRETEND')):
            raise LogProblem('%s is not a demo folder, so it was left alone.' % out)
        shutil.rmtree(out)
    os.makedirs(out)
    with open(os.path.join(out, 'PRETEND'), 'w') as f:
        f.write('Everything in this folder is made up. The demo deletes it on the next run.\n')
    print('Writing pretend logs...')
    write_main(os.path.join(out, 'raw_main'), per_group)
    write_phase0(os.path.join(out, 'raw_phase0'))
    run_check(os.path.join(out, 'raw_main'), os.path.join(out, 'check'))
    run_phase0(os.path.join(out, 'raw_phase0'), os.path.join(out, 'phase0'))
    run_main(os.path.join(out, 'raw_main'), os.path.join(out, 'main'))


def main(words=None):
    parser = argparse.ArgumentParser(description='SENTINEL data checks and analysis')
    parser.add_argument('command', choices=['check', 'phase0', 'main', 'demo'])
    parser.add_argument('raw', nargs='?', help='folder with the raw run folders')
    parser.add_argument('--out', help='where the results go')
    parser.add_argument('--early', action='store_true',
                        help='show results before every group is full. Charts say EARLY LOOK')
    parser.add_argument('--gusts', type=int, default=20, help='demo only: gusts per group')
    args = parser.parse_args(words)
    out = args.out or os.path.join('analysis_out', args.command)
    if args.command != 'demo' and not args.raw:
        parser.error('say which folder has the raw logs')
    try:
        if args.command == 'demo':
            run_demo(out, args.gusts)
        elif args.command == 'check':
            if any(f['level'] == 'STOP' for f in run_check(args.raw, out)):
                return 1
        elif args.command == 'phase0':
            run_phase0(args.raw, out)
        else:
            run_main(args.raw, out, args.early)
    except (LogProblem, SettingUnknown, SettingWrong) as why:
        print('STOPPED: %s' % why)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
