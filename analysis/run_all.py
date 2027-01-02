"""From raw logs to checks, tables and charts.

    python -m analysis.run_all demo                 pretend logs, then everything
    python -m analysis.run_all check RAW_FOLDER     right after a session. Shows no results
    python -m analysis.run_all results RAW_FOLDER   the answers, once all gusts are in

Raw files are only read, never changed. Everything it writes goes in --out.
"""

import argparse
import csv
import json
import os
import sys
from collections import Counter, defaultdict

import numpy as np

from analysis import controller_recordings, phase0
from analysis.charts import Charts
from analysis.discard import blind, in_seconds, judge, off_spot_m, pre_gust_wind
from analysis.logs import (changed_settings, changed_since, check_run, condition_of, find_runs,
                           fingerprints, load_run, number, one_condition_flights, same_gusts,
                           target_changed, wanted_conditions, worth_knowing)
from analysis.measures import CM, measure
from analysis.pretend_data import write_all
from analysis.results import Analysis, battery_effect, headlines, in_words, second_looks
from shared.gust_log import DISCARD_REASONS
from shared.settings import SettingUnknown, SettingWrong, check_src_allows, load
from sim.run_gust import sim_settings

OUTCOMES = {'average_cm': 'average error', 'peak_cm': 'peak error',
            'along_cm': 'error along the path', 'across_cm': 'error across the path',
            'height_cm': 'height error'}
# The two ways to measure path deviation. The one that isn't the main one is shown next to it.
OTHER_MEASURE = {'spot_cm': 'distance from the moving spot', 'push_cm': 'push in the wind direction'}
MAIN_MEASURE = {'horizontal': 'the level distance from the moving spot',
                '3d': 'the distance from the moving spot, with height',
                'push': 'only the push in the wind direction'}


class Stop(Exception):
    """Something a person has to sort out first."""


def save_table(folder, name, rows):
    if not rows:
        return
    with open(os.path.join(folder, name + '.csv'), 'w', newline='') as f:
        writer = csv.DictWriter(f, list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: '%.6g' % v if isinstance(v, float) else v
                             for k, v in row.items()})


def short_name(c):
    late = ', %d ms late' % c.delay_ms if c.delay_ms else ''
    near = ', 0.75 m' if c.spacing == 'near' else ''
    return '%s, %s, %s%s%s' % (c.controller, c.warning, c.gust, late, near)


def load_all(raw, out):
    """Every run, and the settings that go with it. Pretend and real never mix."""
    if os.path.realpath(out).startswith(os.path.realpath(raw) + os.sep) or (
            os.path.realpath(out) == os.path.realpath(raw)):
        raise Stop('--out is inside the raw folder. Pick another place, so raw data stays clean.')
    folders = find_runs(raw)
    if not folders:
        raise Stop('No run folders in %s. They are named like 2027-01-02_T5_run01.' % raw)
    twice = [n for n, k in Counter(map(os.path.basename, folders)).items() if k > 1]
    if twice:
        raise Stop('These runs are there twice, so their gusts would count double: '
                   + ', '.join(twice))
    runs = [load_run(folder) for folder in folders]
    pretend = {run.simulated for run in runs}
    if len(pretend) > 1:
        raise Stop('Pretend and real logs are mixed in this folder. Separate them first.')
    copies = same_gusts(runs)
    if copies:
        raise Stop('The same gusts are in two runs, so they would count double: '
                   + ', '.join('%s and %s' % pair for pair in copies))
    simulated = pretend.pop()
    return runs, simulated, sim_settings() if simulated else load()


def decide(runs, settings):
    """Check every run and apply the discard rules. One row for every gust tried."""
    rows = []
    for run in runs:
        kind = phase0.kind(run)
        drones = phase0.DRONES.get(kind, ('scout', 'follower'))
        check_run(run, settings, drones)
        if kind not in (None, 'spread', 'brace'):
            continue         # these runs answer other questions, so no gust has to count
        purpose = run.settings.get('run', {}).get('purpose', 'missing')
        if kind is None and not run.simulated and purpose != 'main':
            run.problem('run.purpose is %s, so none of its gusts count' % purpose)
            continue
        rules = settings if kind is None else without_unknown_rules(run, settings)
        used = Counter(gust['gust_number'] for gust in run.gusts)
        for gust in run.gusts:
            decision = judge(blind(run, gust, rules, 'scout' in drones), rules)
            state, reasons = decision.state, list(decision.reasons)
            marked = gust['discard_reason']
            if gust['valid'] == '0' and marked not in reasons:
                # Our rules didn't find it, but the flight program threw it out. Believe
                # the flight program, and let a person see that the two disagree.
                run.problem('the flight program says %s, the rules here did not find it' % marked,
                            gust['gust_number'])
                reasons.append(marked)
                state = 'discarded'
            for what in decision.unclear:
                run.problem(what, gust['gust_number'])
            if used[gust['gust_number']] > 1 and gust['valid'] != '0':
                state = 'undecided'          # their readings can't be told apart
            rows.append({
                'run': run.name, 'gust_number': gust['gust_number'],
                'flight': '%s flight %s' % (run.name, gust['flight_number']),
                'condition': condition_of(gust, settings), 'phase0': kind or '',
                'state': state, 'reasons': sorted(set(reasons), key=DISCARD_REASONS.index),
                'details': decision.details + decision.unclear,
                'follower_battery_id': gust['follower_battery_id'],
                'follower_battery_v': number(gust['follower_battery_v']),
                'warning_never_sent': int(gust['warning'] != 'none'
                                          and gust['warning_sent_shared_us'] == ''),
                # The drone flew on plain PID from then on. The plan doesn't throw these out.
                'learning_off': int(bool(gust.get('learning_off_reason'))),
                '_run': run, '_gust': gust})
    return rows


def without_unknown_rules(run, settings):
    """Phase 0 measures these limits itself, so its own gusts can't wait for them.

    Main tests never come here: without a limit they stop.
    """
    anything = {'battery.min_usable_v': 0.0, 'battery.max_usable_v': 99.0,
                'limits.max_pre_gust_wind_m_s': np.inf}
    unknown = {name: value for name, value in anything.items() if settings.is_unknown(name)}
    for name in unknown:
        run.problem('%s is not known yet, so that rule was not checked. Check again once it is '
                    'filled in' % name)
    return settings.changed(unknown)


def count_table(rows, settings):
    """Tried, valid and thrown out for every condition. No results in here."""
    groups = wanted_conditions(settings)
    target = settings.get('gusts_needed.per_condition')
    limit = settings.get('analysis.max_discard_share')
    main = [r for r in rows if not r['phase0']]
    planned = [(group, c) for group, members in groups.items() for c in members]
    planned += [('not in the plan', c) for c in sorted({r['condition'] for r in main}
                                                       - {c for _, c in planned})]
    result = []
    for group, c in planned:
        mine = [r for r in main if r['condition'] == c]
        states = Counter(r['state'] for r in mine)
        why = Counter(reason for r in mine for reason in r['reasons'])
        share = states['discarded'] / len(mine) if mine else 0.0
        result.append({
            'group': group, 'condition': short_name(c), 'tried': len(mine),
            'valid': states['valid'], 'target': target,
            'still_needed': max(0, target - states['valid']) if group != 'not in the plan' else 0,
            'undecided': states['undecided'], 'discarded': states['discarded'],
            'discarded_percent': 100 * share, 'refly_whole_condition': int(share > limit),
            'warning_never_sent': sum(r['warning_never_sent'] for r in mine),
            'learning_switched_off': sum(r['learning_off'] for r in mine
                                         if r['state'] == 'valid')}
            | {reason: why[reason] for reason in DISCARD_REASONS})
    return result


def check(runs, settings, out, stamp):
    """The log checker. Returns one row for every gust. Shows no results on purpose."""
    rows = decide(runs, settings)
    counts = count_table(rows, settings)
    problems = [p._asdict() for run in runs for p in run.problems]
    main_runs = [r for r in runs if phase0.kind(r) is None]
    problems += [p._asdict() for p in changed_settings(main_runs)
                 + changed_since(main_runs, settings) + target_changed(main_runs, settings)
                 + worth_knowing(main_runs) + one_condition_flights(main_runs, settings)]
    problems += [{'run': file.split('/')[0], 'gust_number': '', 'what': '%s %s since an earlier '
                  'check' % (file.split('/')[1], what)} for file, what in edited(runs, out)]
    save_table(out, 'problems', problems)
    save_table(out, 'valid_gusts', counts)
    save_table(out, 'discards', [
        {'run': r['run'], 'gust_number': r['gust_number'], 'state': r['state'],
         'reasons': ' '.join(r['reasons']), 'details': '; '.join(r['details'])}
        for r in rows if r['state'] != 'valid'])
    again = fly_again(rows)
    save_table(out, 'fly_again', again)
    if any(not r['phase0'] for r in rows):
        charts = Charts(out, stamp)
        charts.progress(counts)
        charts.discards(counts)
    states = Counter(r['state'] for r in rows)
    print('%d runs, %d gusts tried: %d valid, %d thrown out, %d undecided'
          % (len(runs), len(rows), states['valid'], states['discarded'], states['undecided']))
    print('%d problems found%s' % (len(problems), ', see problems.csv' if problems else ''))
    for what, times in Counter(p['what'] for p in problems).most_common(8):
        print('  %dx %s' % (times, what))
    flown = [c for c in counts if c['tried']]
    for c in flown:
        if c['refly_whole_condition']:
            print('  REFLY: %s lost %.0f%% of its gusts' % (c['condition'], c['discarded_percent']))
    if again:
        print('  FLY AGAIN: the gust plan thinks %d gusts are done, but they were thrown out here. '
              'Put them back: python -m rig.plan redo_all PLAN_FILE %s' % (
                  len(again), os.path.join(out, 'fly_again.csv')))
    return rows, counts


def fly_again(rows):
    """Main gusts the flight program accepted and the rules here threw out. The gust plan doesn't
    know about these, so without this list nobody would replace them (Addendum 1, section 4)."""
    return [{'run': r['run'], 'gust_number': r['gust_number'], 'reason': r['reasons'][0]}
            for r in rows if not r['phase0'] and r['state'] == 'discarded'
            and r['_gust']['valid'] == '1']


def edited(runs, out):
    """Raw files that changed or went missing since an earlier check with the same --out."""
    path, now = os.path.join(out, 'raw_fingerprints.json'), fingerprints(runs)
    before = {}
    if os.path.exists(path):
        with open(path) as f:
            before = json.load(f)
    with open(path, 'w') as f:
        json.dump(now | before, f, indent=1)      # the first code stays, so an edit keeps showing
    return [(file, 'changed' if file in now else 'is missing')
            for file, code in before.items() if now.get(file) != code]


def do_phase0(runs, rows, settings, out, stamp):
    """Wind maps, travel times, drift, battery range, gust spread and the controller recordings."""
    groups = defaultdict(list)
    for run in runs:
        if phase0.kind(run):
            groups[phase0.kind(run)].append(run)
    if not groups:
        return []
    charts, lines = Charts(out, stamp), ['## Phase 0', '']
    maps = phase0.wind_maps(groups['map'], settings)
    travel = phase0.travel_times(groups['travel'], settings)
    drift = phase0.drift(groups['path'], settings)
    battery = phase0.battery_gusts(groups['battery'], settings)
    window = phase0.battery_range(battery, settings)
    repeats = [measured(r, settings) for r in rows if r['phase0'] == 'spread'
               and r['state'] == 'valid']
    spread = phase0.gust_spread(repeats, settings)
    lean = phase0.leans(groups['lean'], settings)
    steps = controller_recordings.step_delays(groups['steps'], settings)
    braced = [r for r in rows if r['phase0'] == 'brace']
    brace, best_lean = controller_recordings.brace_leans(
        [measured(r, settings) if r['state'] == 'valid' else r for r in braced], settings)
    scout = controller_recordings.scout_wind(groups['scout'], settings)
    tried = [r for r in rows if r['phase0'] == 'spread']
    gaps = sum('radio_packet_lost' in r['reasons'] for r in tried)
    calm = []
    for run in groups['travel'] + groups['spread']:
        for gust in run.gusts:
            zero, wind = number(gust['flap_switch_shared_us']), run.wind.get(gust['gust_number'])
            if wind is not None and np.isfinite(zero) and phase0.at_main_test_spot(wind, settings):
                told = (number(gust['flap_command_shared_us']) - zero) / 1e6
                calm.append(pre_gust_wind(in_seconds(wind, zero), told,
                                          settings.get('analysis.before_gust_s')))
    best, left_out = phase0.test_wind(drift, maps, settings) if drift else (None, [])
    speed = best['fan_percent'] if best else None
    suggested = phase0.suggested_settings(travel, window, [c for c in calm if c is not None],
                                          settings, speed)
    for name, table in (('wind_map', maps), ('travel_time', travel), ('drift', drift),
                        ('battery', battery), ('battery_range', [window] if window else []),
                        ('gust_spread', spread), ('lean', lean), ('steps', steps), ('brace', brace),
                        ('brace_best', best_lean), ('scout_wind', scout),
                        ('suggested_settings', suggested)):
        save_table(out, 'phase0_' + name, table)
    charts.maps(maps)
    speeds = {r['fan_percent'] for r in travel}
    charts.travel([r for r in travel if len(speeds) == 1 or r['fan_percent'] == speed], settings.get('positions.follower_height_m'),
                  settings.get('positions.follower_y_m'))
    charts.drift(drift)
    charts.battery(battery, window)
    if drift:
        lines.append('- Test wind: ' + (
            'fans at %g%%, best path is the %s. Wind at the scout spot: %.2f m/s' % (
                best['fan_percent'], best['path'],
                phase0.wind_at_scout(maps, best['fan_percent'], settings)) if best else
            'not found yet. No fan speed met every rule'))
        lines += ['  - ' + note for note in left_out]
    if window:
        lines.append('- Battery: usable from %.2f to %.2f V%s' % (
            window['min_usable_v'], window['max_usable_v'],
            ' (%s)' % window['note'] if window['note'] else ''))
    for r in lean:
        lines.append('- Lean check, %s at %g%%: asked for up to %.1f degrees%s' % (
            r['gust_type'], r['fan_percent'], r['most_lean_deg'],
            '. Use a lower fan speed' if r['use_a_lower_fan_speed'] else ''))
    if tried:
        lines.append('- %d of %d repeat gusts had a gap of more than %g ms in the readings. In a '
                     'main test the learning controller would switch off' % (
                         gaps, len(tried), settings.get('analysis.max_reading_gap_ms')))
    for s in spread:
        lines.append('- Error varies by %.0f%% from gust to gust. With %d gusts per condition, the '
                     'smallest benefit we would reliably see is about %.0f%% for one gust type and '
                     '%.0f%% for all of them together' % (
                         s['spread_percent'], settings.get('gusts_needed.per_condition'),
                         s['smallest_benefit_seen_one_gust_type_percent'],
                         s['smallest_benefit_seen_all_gust_types_percent']))
    lines += controller_recordings.steps_in_words(steps)
    lines += controller_recordings.brace_in_words(brace, best_lean, len(braced))
    lines += controller_recordings.scout_in_words(
        scout, sum(len(run.gusts) for run in groups['scout']))
    lines += ['- %s = %s (%s)' % (s['setting'], s['value'], s['where_it_comes_from'])
              for s in suggested]
    return lines + ['']


def measured(row, settings):
    """A row of the gust table, with its outcomes added."""
    zero = number(row['_gust']['flap_switch_shared_us'])
    drone = in_seconds(row['_run'].samples[row['gust_number'], 'follower'], zero)
    return row | measure(drone, settings)


def thrown_out_but_seen(rows, settings):
    """Gusts to put back for the second looks: (tilt limit only, landed because it drifted).

    Gusts without a warning push the drone hardest, so they get thrown out for tilt
    most often. That could make the scout look less useful than it is.
    """
    limit, tilted, stopped = settings.get('limits.land_if_off_spot_m'), [], []
    for r in rows:
        if r['reasons'] == ['tilt_limit']:
            tilted.append(measured(r, settings))
        elif 'stopped_early' in r['reasons'] and 'flap_switch_missing' not in r['reasons']:
            zero = number(r['_gust']['flap_switch_shared_us'])
            drone = r['_run'].samples.get((r['gust_number'], 'follower'))
            if drone is None:
                continue
            drone = in_seconds(drone, zero)
            if np.nanmax(off_spot_m(drone)[drone['t'] >= 0], initial=0) > limit:
                stopped.append(r | {'average_cm': CM * limit, 'peak_cm': CM * limit})
    return tilted, stopped


def tilt_by_test(rows, settings):
    """For T1 to T6: (test, controller, warning, thrown out for tilt, tried).

    If one test loses more gusts than another, the comparison may not be fair.
    """
    main, result = set(wanted_conditions(settings)['main']), []
    for test in sorted(settings.names('tests')):
        side = tuple(settings.get('tests.%s.%s' % (test, k)) for k in ('controller', 'warning'))
        mine = [r for r in rows if not r['phase0'] and r['condition'] in main
                and r['condition'][:2] == side]
        result.append((test, *side, sum('tilt_limit' in r['reasons'] for r in mine), len(mine)))
    return result


def results(rows, counts, settings, out, stamp):
    """The answers. Only for when every gust is in."""
    planned = {c for group in wanted_conditions(settings).values() for c in group}
    main = [r for r in rows if not r['phase0'] and r['condition'] in planned]
    valid = [measured(r, settings) for r in main if r['state'] == 'valid']
    if not valid:
        return ['No valid gusts in the main tests yet.', '']
    save_table(out, 'gusts_measured', [
        {k: v for k, v in r.items() if k[0] != '_' and k not in
         ('condition', 'reasons', 'details', 'phase0', 'state')} | r['condition']._asdict()
        for r in valid])

    charts, averages, everything, answers = Charts(out, stamp), [], [], {}
    measure_used = settings.get('analysis.deviation')
    other = 'push_cm' if measure_used == 'horizontal' else 'spot_cm'
    for outcome, called in (OUTCOMES | {other: OTHER_MEASURE[other]}).items():
        a = answers[outcome] = Analysis(valid, settings, outcome)
        for c, i in a.table.place.items():
            low, high = a.interval(a.redrawn[:, i])
            averages.append({'outcome': outcome} | c._asdict() | {
                'gusts': int((a.table.in_condition == i).sum()), 'value': float(a.now[i]),
                'low': low, 'high': high})
        for part in ('main', 'extra_for_learning', 'by_gust', 'by_delay', 'spacing'):
            everything += [{'outcome': outcome, 'part': part} | e._asdict()
                           for e in getattr(a, part)()]
        if outcome in ('average_cm', 'peak_cm'):
            charts.averages([r for r in averages if r['outcome'] == outcome], called,
                            '%s in each condition' % called.capitalize())
    first = answers['average_cm']
    crossings = first.crossing()
    october = first.october_leftovers(crossings)
    looks = second_looks(valid, *thrown_out_but_seen(main, settings), settings)
    battery = battery_effect(valid, settings)
    corrected = first.corrected()
    others = [{'condition': short_name(c), 'gusts': len(mine),
               'never_recovered_percent': 100 * float(np.mean([1 - r['recovered'] for r in mine])),
               'recovery_s_capped': float(np.mean([r['recovery_s'] for r in mine])),
               'variance_cm2': float(np.mean([r['variance_cm2'] for r in mine])),
               'peak_tilt_deg': float(np.mean([r['peak_tilt_deg'] for r in mine])),
               'before_gust_cm': float(np.mean([r['before_cm'] for r in mine]))}
              for c in first.table.conditions
              for mine in [[r for r in valid if r['condition'] == c]]]
    for name, table in (('averages', averages), ('answers', everything),
                        ('delay_crossing', crossings), ('october_tests', october),
                        ('second_looks', looks), ('main_tests_corrected', corrected), ('battery_effect', battery),
                        ('other_outcomes', others)):
        save_table(out, name, table)
    mine = [e for e in everything if e['outcome'] == 'average_cm']
    charts.benefits(mine)
    charts.shares(mine)
    charts.delays(mine, crossings, settings.get('analysis.delay_sweep_gust'))
    charts.spacing(mine)

    lines = ['## Main test: %d valid gusts in %d flights' % (len(valid), first.table.flights), '',
             'Benefit means error removed. Above zero is better. Error is %s (analysis.deviation).'
             % MAIN_MEASURE[measure_used], '']
    lines += ['In percent, and how much of the possible benefit the scout gets:', '']
    lines += ['- ' + in_words(e) for e in first.main() if not e.name.endswith('_cm')]
    lines += ['', 'In cm. The October plan (sections 3 and 18) decides "it helped" on this one. '
              'The two can disagree, because percent counts a small gust as much as a big one:', '']
    lines += ['- ' + in_words(e) for e in first.main() if e.name.endswith('_cm')]
    lines += ['', 'Gusts thrown out for the tilt limit, in each main test. If the numbers differ a '
              'lot, the comparison may not be fair. second_looks.csv has the answers with the '
              'gusts that had no other problem put back in.', '']
    lines += ['- %s (%s, %s): %d of %d tried%s' % (
        test, controller, 'no warning' if warning == 'none' else warning + ' warning', thrown, tried,
        ', %.1f%%' % (100 * thrown / tried) if tried else '')
        for test, controller, warning, thrown, tried in tilt_by_test(main, settings)]
    lines += ['', '## Same answers, drawing whole flights (proposed, needs approval)', '']
    lines += ['- ' + in_words(e) for e in
              headlines(valid, settings, resample='flight').values()]
    lines += ['', '## Not in the approved plan, shown as extras', '']
    lines += ['- ' + in_words(e) for e in first.extra_for_learning()]
    lines += ['- %s: p = %.3g, or %.3g with the stricter bar for testing %d things' % (
        r['label'], r['p_two_sided'], r['p_after_holm'], len(corrected)) for r in corrected]
    lines += ['', '## The same, measured the other way: %s' % OTHER_MEASURE[other], '']
    lines += ['- ' + in_words(e) for e in answers[other].main()]
    lines += ['', '## The same with peak error', '']
    lines += ['- ' + in_words(e) for e in answers['peak_cm'].main() if e.name.endswith('percent')]
    lines += ['', '## Delay', '']
    lines += ['- ' + in_words(e) for e in first.by_delay() if e.name.startswith('slope')]
    for c in crossings:
        lines.append('- Stops helping, %s method%s: %s' % (
            c['method'], ' (main)' if c['main_method'] else '',
            '%.0f ms (95%% interval %.0f to %.0f). %.0f%% of redraws had no crossing' % (
                c['crossing_ms'], c['low_ms'], c['high_ms'],
                c['redraws_without_crossing_percent']) if not c['note'] else c['note']))
        if not c['note']:
            lines.append('  - predicted %.0f ms, so it is %s the %d ms the plan allows' % (
                c['predicted_ms'], 'within' if c['within_plan'] else 'NOT within',
                settings.get('analysis.crossing_within_ms')))
    lines += ['', '## Spacing', '']
    lines += ['- ' + in_words(e) for e in first.spacing() if e.name.endswith('percent')]
    lines += ['', '## October tests that could still be run (the team decides which stay)', '']
    lines += ['- %s: %.3g %s, expected %s, p = %.3g%s%s' % (
        r['label'], r['value'], r['unit'], r['october_expected'], r['p_one_sided'],
        ', after Holm %.3g' % r['p_after_holm'] if r['p_after_holm'] != '' else '',
        '. ' + r['note'] if r['note'] else '') for r in october]
    short = [c for c in counts if c['still_needed']]
    never = sum(c['warning_never_sent'] for c in counts)
    off = sum(c['learning_switched_off'] for c in counts)
    lines += ['', '## Watch out for', '',
              '- %d conditions are short of their target' % len(short),
              '- %d conditions lost so many gusts that the plan says to fly them all again' % sum(
                  c['refly_whole_condition'] for c in counts),
              '- %d gusts had a warning that was never sent. They count' % never,
              '- The learning part switched itself off in %d valid gusts. They count%s' % (
                  off, '' if not off else '. second_looks.csv has the answers without them'
                  if any('switched off' in look['look'] for look in looks) else
                  '. Without them a condition would be empty, so there is no second look'),
              '- Thrown-out gusts by condition: valid_gusts.csv',
              '- The main answers with other choices: second_looks.csv', '']
    return lines


def ready_for_results(counts, simulated, settings, early, changed=()):
    """Real results wait for approved rules and for all the gusts. This prevents peeking."""
    if simulated:
        return
    try:
        settings.get('analysis.approved_by')
    except SettingUnknown as problem:
        raise Stop('No results yet. Someone has to approve the analysis choices before anyone '
                   'sees a result.\n%s' % problem)
    try:
        check_src_allows(settings)
    except SettingWrong as problem:
        raise Stop('No results yet. %s' % problem)
    if changed:
        raise Stop('No results yet: settings that have to stay the same differ between runs, or '
                   'from now. A '
                   'person has to decide which runs to keep. %s: %s'
                   % (changed[0].run, changed[0].what))
    # The delay sweep and the spacing test can be cut (Addendum 1). The main tests can't.
    short = [c for c in counts if c['still_needed'] and (c['tried'] or c.get('group') == 'main')]
    refly = [c['condition'] for c in counts if c.get('refly_whole_condition')]
    if refly and not early:
        raise Stop('No results yet: the approved plan (section 26) says to fly a whole condition '
                   'again if more than %.0f%% of its gusts were thrown out. Fly these again and '
                   'move their old runs out: %s' % (
                       100 * settings.get('analysis.max_discard_share'), '; '.join(refly)))
    if short and not early:
        raise Stop('No results yet: %d conditions are short of %d valid gusts (see '
                   'valid_gusts.csv). Looking early can change what we do next. If the team '
                   'decides to anyway, add --early, and every output will say so.'
                   % (len(short), counts[0]['target']))


def main(words=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('what', choices=['demo', 'check', 'results'])
    parser.add_argument('raw', nargs='?', help='folder with raw run folders')
    parser.add_argument('--out', default='analysis_out', help='where tables and charts go')
    parser.add_argument('--early', action='store_true', help='show real results before all '
                        'gusts are in. Everything gets marked')
    parser.add_argument('--no-effect', action='store_true', help='demo: plant no effect at all')
    parser.add_argument('--gusts', type=int, help='demo: gusts per condition (normally 80)')
    parser.add_argument('--seed', type=int, default=1, help='demo: random seed')
    args = parser.parse_args(words)
    try:
        if args.what == 'demo':
            args.raw = args.raw or os.path.join(args.out, 'pretend_raw')
            if os.path.exists(args.raw):
                raise Stop('%s already exists. Delete it or pick another --out.' % args.raw)
            print('Writing pretend raw logs. This takes a minute.')
            write_all(args.raw, sim_settings(), seed=args.seed, effect=not args.no_effect,
                      per_condition=args.gusts)
            args.out = os.path.join(args.out, 'tables_and_charts')
        elif not args.raw:
            raise Stop('Say which folder has the raw logs.')
        runs, simulated, settings = load_all(args.raw, args.out)
        os.makedirs(args.out, exist_ok=True)
        stamp = 'SIMULATED DATA' if simulated else 'NOT FINISHED' if args.early else ''
        rows, counts = check(runs, settings, args.out, stamp)
        if args.what == 'check':
            print('Tables are in ' + args.out)
            return
        # Phase 0 has no conditions to compare, so it doesn't wait for the main tests.
        lines = ['# %s' % (stamp or 'SENTINEL results'), '']
        if simulated:
            lines += ['Made-up numbers for testing code. Never quote them.', '']
        lines += do_phase0(runs, rows, settings, args.out, stamp)
        if any(not r['phase0'] for r in rows):
            tests = [r for r in runs if phase0.kind(r) is None]
            ready_for_results(counts, simulated, settings, args.early,
                              target_changed(tests, settings) + changed_settings(tests)
                              + changed_since(tests, settings))
            lines += results(rows, counts, settings, args.out, stamp)
        with open(os.path.join(args.out, 'summary.md'), 'w') as f:
            f.write('\n'.join(lines))
        with open(os.path.join(args.out, 'settings_for_this_analysis.json'), 'w') as f:
            json.dump(settings.group('analysis'), f, indent=1)
        print('\n'.join(lines))
        print('Tables and charts are in ' + args.out)
    except (Stop, SettingUnknown) as problem:
        sys.exit('STOPPED: %s' % str(problem).removeprefix('STOPPED: '))


if __name__ == '__main__':
    main()
