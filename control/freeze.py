"""Freezes the controllers and the wind estimate before the main trials.

Freezing copies every setting and every fitted number that could change a
result into one file, with a version name and a fingerprint. If anything in the
file is edited later, the fingerprint no longer fits.

    python -m control.freeze v1                 makes frozen/v1.json
    python -m control.freeze v1 --check         checks it against the settings now

check_ready_to_fly(settings) is for the programs that fly. It never lets numbers
fitted to pretend data fly. For run.purpose "main" it also stops unless
everything is frozen and unchanged.
"""

import argparse
import datetime
import hashlib
import json
import os

from shared.settings import SettingUnknown, SettingWrong, controller_and_warning, load

# Everything here has to stay the same for every main trial. What the gust plan changes from
# gust to gust isn't here: run.test, run.gust_type, run.spacing and run.added_delay_ms.
# Every gust type is frozen with its own size, its own measured strength and its own travel times.
FROZEN_GROUPS = ['pid', 'controller', 'learning', 'warning_response', 'estimator', 'limits',
                 'paths', 'positions', 'battery', 'analysis']
FROZEN_SETTINGS = ['warning.min_travel_speed_m_s', 'warning.front_speed_share',
                   'warning.detect_above_m_s',
                   'warning.watch_before_sending_ms', 'warning.radio_hop_ms',
                   'flight.aim_ahead_s', 'flight.max_command_shift_m',
                   'run.path', 'run.fan_pattern', 'run.fan_percent', 'run.warning_route',
                   'run.scout_moves', 'gust_schedule.flaps_open_at_lap_share',
                   'gust_schedule.wait_min_s', 'gust_schedule.wait_max_s']
NOT_FROZEN = ['analysis.approved_by']      # who agreed, not a number. It may be filled in later
FITTED = ['learning.fitted_file', 'estimator.fitted_file']
PURPOSES = ('practice', 'calibration', 'main')


class NotFrozen(Exception):
    """A main trial can't start with these settings."""


def fingerprint(contents):
    """The same contents always give the same fingerprint. Any change gives another."""
    contents = {k: v for k, v in contents.items() if k != 'fingerprint'}
    return hashlib.sha256(json.dumps(contents, sort_keys=True).encode()).hexdigest()


def what_to_freeze(settings):
    path, allowed = settings.get('run.path'), settings.get('paths.main_test_paths')
    if path not in allowed:
        raise NotFrozen('STOPPED: run.path is %s, and the main tests only use: %s '
                        '(paths.main_test_paths).' % (path, ', '.join(allowed)))
    main_gusts = settings.get('gust_schedule.main_gusts')
    values = {group + '.' + name: settings.get(group + '.' + name)
              for group in FROZEN_GROUPS + ['gusts.' + gust for gust in settings.names('gusts')]
              for name in settings.names(group)
              # No main trial flies G-med, and Phase 0 doesn't measure its travel time up close.
              if not (name.startswith('travel_time_') and group[len('gusts.'):] not in main_gusts)
              and group + '.' + name not in NOT_FROZEN}
    values |= {name: settings.get(name) for name in FROZEN_SETTINGS}
    fitted = {}
    for name in FITTED:
        if settings.get(name) == 'none':
            raise NotFrozen('STOPPED: %s is "none", so there is nothing to freeze.' % name)
        with open(settings.get(name)) as f:
            fitted[name] = json.load(f)
    return values, fitted


def freeze(settings, version, folder='frozen'):
    """Write the frozen file. Refuses to write over an older one."""
    values, fitted = what_to_freeze(settings)
    contents = {'version': version, 'frozen_on': datetime.date.today().isoformat(),
                'simulated': any(f['simulated'] for f in fitted.values()),
                'settings': values, 'fitted': fitted}
    contents['fingerprint'] = fingerprint(contents)
    os.makedirs(folder, exist_ok=True)
    file = os.path.join(folder, version + '.json')
    with open(file, 'x') as f:           # 'x' stops if the file exists
        json.dump(contents, f, indent=1)
    return file


def load_frozen(file):
    with open(file) as f:
        contents = json.load(f)
    if contents.get('fingerprint') != fingerprint(contents):
        raise NotFrozen('STOPPED: %s was changed after it was frozen.' % file)
    return contents


def check_ready_to_fly(settings):
    """Call this before takeoff. Returns the frozen contents, or None if not a main trial."""
    purpose = settings.get('run.purpose')
    if purpose not in PURPOSES:
        raise SettingWrong('run.purpose is %r. It has to be one of: %s'
                           % (purpose, ', '.join(PURPOSES)))
    controller, warning = controller_and_warning(settings)
    needed = (['learning.fitted_file'] if controller == 'learning' else []) + (
        ['estimator.fitted_file'] if warning == 'scout' else [])
    for name in needed:
        if settings.get(name) == 'none':
            raise NotFrozen('STOPPED: this test needs %s, and it is "none".' % name)
        with open(settings.get(name)) as f:
            if json.load(f)['simulated']:
                raise NotFrozen('STOPPED: %s was made from pretend data. Never fly it.' % name)
    if purpose != 'main':
        return None
    file = settings.get('run.frozen_file')
    if file == 'none':
        raise NotFrozen('STOPPED: a main trial needs run.frozen_file. Freeze the settings first.')
    contents = load_frozen(file)
    if contents['simulated']:
        raise NotFrozen('STOPPED: %s was made from pretend data.' % file)
    try:
        values, fitted = what_to_freeze(settings)
    except SettingUnknown as why:
        raise NotFrozen(str(why))
    changed = [name for name in contents['settings'].keys() | values.keys()
               if contents['settings'].get(name) != values.get(name)]
    changed += [name + ' (its contents)' for name in FITTED
                if contents['fitted'][name] != fitted[name]]
    if changed:
        raise NotFrozen('STOPPED: changed since %s was frozen: %s'
                        % (contents['version'], ', '.join(sorted(changed))))
    return contents


def main(words=None):
    parser = argparse.ArgumentParser(description='Freeze the settings for the main trials.')
    parser.add_argument('version', help='a name, such as v1')
    parser.add_argument('--check', action='store_true', help='only check, change nothing')
    args = parser.parse_args(words)
    if args.check:
        file = os.path.join('frozen', args.version + '.json')
        check_ready_to_fly(load().changed({'run.purpose': 'main', 'run.frozen_file': file}))
        print(file + ' matches the settings.')
    else:
        print('Wrote ' + freeze(load(), args.version))


if __name__ == '__main__':
    main()
